"""Normalize pre-match football evidence against a canonical schedule."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import math
import unicodedata

OUTCOMES = ("home", "draw", "away")
SOURCES = ("offer", "reference-a", "reference-b")
Clock = datetime


class EvidenceError(ValueError):
    """Evidence or schedule data violate the research contract."""


def json_text(value: object) -> str:
    return json.dumps(value, sort_keys=True, indent=2, ensure_ascii=True, allow_nan=False) + "\n"


def fingerprint(value: object) -> str:
    return sha256(json_text(value).encode("utf-8")).hexdigest()


def utc(value: str) -> Clock:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise EvidenceError("invalid timestamp") from exc
    if parsed.utcoffset() is None:
        raise EvidenceError("timestamp requires an explicit offset")
    return parsed.astimezone(timezone.utc)


def name_key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def decimal_price(value: float) -> float:
    if type(value) not in (float, int) or not 1 < value <= 1000:
        raise EvidenceError("decimal price outside (1, 1000]")
    return float(value)


@dataclass(frozen=True)
class Fixture:
    id: str
    league: str
    home: str
    away: str
    kickoff: str
    decision: str
    close: str

    def __post_init__(self) -> None:
        if not all(value.strip() for value in (self.id, self.league, self.home, self.away)):
            raise EvidenceError("empty fixture identity")
        if name_key(self.home) == name_key(self.away):
            raise EvidenceError("fixture teams must be distinct")
        if not utc(self.decision) < utc(self.close) < utc(self.kickoff):
            raise EvidenceError("require decision < close < kickoff")


@dataclass(frozen=True)
class RawQuote:
    id: str
    source: str
    event: str
    league: str
    home: str
    away: str
    kickoff: str
    market: str
    observed: str
    received: str
    provenance: str
    selections: tuple[tuple[str, float], ...]


@dataclass(frozen=True)
class Quote:
    id: str
    fixture: str
    source: str
    event: str
    observed: Clock
    received: Clock
    prices: tuple[float, float, float]


def normalize(
    raw: RawQuote, schedule: tuple[Fixture, ...], aliases: dict[tuple[str, str], str]
) -> Quote:
    if raw.source not in SOURCES or raw.provenance != "invented-tape/v1":
        raise EvidenceError("unsupported provenance")
    if not raw.id.strip() or not raw.event.strip():
        raise EvidenceError("empty evidence or source event ID")
    if raw.market != "football/full-time/1x2":
        raise EvidenceError("unsupported market")

    def resolve(label: str) -> str:
        label = name_key(label)
        return name_key(aliases.get((raw.source, label), label))

    home, away = resolve(raw.home), resolve(raw.away)
    kickoff = utc(raw.kickoff)
    matches = [
        fixture for fixture in schedule
        if (name_key(raw.league), home, away)
        == (name_key(fixture.league), name_key(fixture.home), name_key(fixture.away))
        and abs(kickoff - utc(fixture.kickoff)) <= timedelta(minutes=3)
    ]
    if len(matches) != 1:
        raise EvidenceError("ambiguous fixture" if matches else "unmatched fixture")
    fixture = matches[0]
    observed, received = utc(raw.observed), utc(raw.received)
    if not observed <= received < min(kickoff, utc(fixture.kickoff)):
        raise EvidenceError("invalid observation/receipt ordering or kickoff boundary")

    labels = {"1": "home", "x": "draw", "2": "away", **{key: key for key in OUTCOMES}}
    prices = {}
    for label, price in raw.selections:
        key = name_key(label)
        side = labels.get(key)
        if side is None:
            side = {home: "home", away: "away"}.get(resolve(label))
        if side is None or side in prices:
            raise EvidenceError("unknown or duplicate outcome")
        prices[side] = decimal_price(price)
    if prices.keys() != set(OUTCOMES):
        raise EvidenceError("incomplete three-way market")
    return Quote(raw.id, fixture.id, raw.source, raw.event, observed, received,
                 (prices["home"], prices["draw"], prices["away"]))


def ingest(
    raws: tuple[RawQuote, ...], schedule: tuple[Fixture, ...],
    aliases: dict[tuple[str, str], str], expected: dict[str, str],
    *, cutoff: Clock | None = None,
) -> tuple[list[Quote], dict[str, str]]:
    """Quarantine conflicts before any as-of selection."""
    if not schedule or len({fixture.id for fixture in schedule}) != len(schedule):
        raise EvidenceError("schedule needs unique fixture IDs")
    eligible = []
    rejected = {}
    for raw in raws:
        if cutoff is not None:
            try:
                if utc(raw.received) > cutoff:
                    continue
            except EvidenceError as exc:
                rejected[raw.id] = str(exc)
                continue
        eligible.append(raw)
    counts = Counter(raw.id for raw in eligible)
    if cutoff is None:
        rejected.update({key: "missing manifest evidence" for key in expected.keys() - counts.keys()})
    accepted = []
    for raw in sorted(eligible, key=lambda item: item.id):
        try:
            if counts[raw.id] != 1:
                raise EvidenceError("duplicate evidence ID")
            if raw.id not in expected:
                raise EvidenceError("evidence absent from manifest")
            try:
                actual = fingerprint(asdict(raw))
            except (TypeError, ValueError) as exc:
                raise EvidenceError("unserializable evidence") from exc
            if actual != expected[raw.id]:
                raise EvidenceError("manifest fingerprint mismatch")
            accepted.append(normalize(raw, schedule, aliases))
        except EvidenceError as exc:
            rejected[raw.id] = str(exc)

    event_map, fixture_map, ticks = defaultdict(set), defaultdict(set), Counter()
    for quote in accepted:
        event_map[(quote.source, quote.event)].add(quote.fixture)
        fixture_map[(quote.source, quote.fixture)].add(quote.event)
        ticks[(quote.source, quote.fixture, quote.observed)] += 1
    clean = []
    for quote in accepted:
        if (len(event_map[(quote.source, quote.event)]) != 1
                or len(fixture_map[(quote.source, quote.fixture)]) != 1):
            rejected[quote.id] = "conflicting source event mapping"
        elif ticks[(quote.source, quote.fixture, quote.observed)] != 1:
            rejected[quote.id] = "conflicting source observation clock"
        else:
            clean.append(quote)
    return clean, rejected


def as_of(
    quotes: list[Quote], fixture: str, source: str, cutoff: Clock, max_age: timedelta
) -> Quote | None:
    eligible = (
        quote for quote in quotes
        if quote.fixture == fixture and quote.source == source
        and cutoff - max_age <= quote.observed <= quote.received <= cutoff
    )
    return max(eligible, key=lambda quote: quote.observed, default=None)


def devig(prices: tuple[float, float, float]) -> tuple[float, ...]:
    if len(prices) != len(OUTCOMES):
        raise EvidenceError("de-vig requires three prices")
    implied = tuple(1 / decimal_price(price) for price in prices)
    total = math.fsum(implied)
    return tuple(value / total for value in implied)
