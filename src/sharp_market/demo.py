"""Invented replay that joins settled acquisition evidence to market research."""

from __future__ import annotations

from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .evidence import EvidenceError, Fixture, RawQuote, fingerprint, ingest, utc
from .ledger import Ledger, Plan, Work
from .research import evaluate

BASE = datetime(2042, 4, 6, 18, tzinfo=timezone.utc)
LEAGUE = "Copper Lantern League"
MARKET = "football/full-time/1x2"
PROVENANCE = "invented-tape/v1"
REPLAY_VERSION = "synthetic-replay/v1"
# This digest covers the schedule, alias registry, planner settings and every batch.
TAPE_AUTHORITY = "008b223a47e503c844b950544ea34fa38f01b6578fcaec93e5a6625e9719a1b5"


def _time(minutes: int) -> str:
    return (BASE + timedelta(minutes=minutes)).isoformat()


def build_tape() -> tuple[tuple[Fixture, ...], dict, dict[str, tuple[RawQuote, ...]]]:
    fixtures = tuple(
        Fixture(id, LEAGUE, home, away, _time(0), _time(-75), _time(-4))
        for id, home, away in (
            ("ember", "Ember Vale", "Tin Orchard"),
            ("rune", "Rune Harbor", "Glass Jetty"),
            ("fern", "Fern Causeway", "Inkwell Hill"),
            ("moss", "Moss Thread", "Cinder Panel"),
        )
    )
    aliases = {("reference-b", fixture.home.split()[0].casefold()): fixture.home
               for fixture in fixtures}

    def quote(fixture: Fixture, tag: str, source: str, observed: int, received: int,
              prices: tuple[float, float, float]) -> RawQuote:
        home = fixture.home.split()[0] if source == "reference-b" else fixture.home
        labels = {
            "offer": ("1", "X", "2"),
            "reference-a": ("home", "draw", "away"),
            "reference-b": (home, "draw", fixture.away),
        }[source]
        return RawQuote(
            f"{fixture.id}-{tag}-{source}", source, f"{source}:{fixture.id}",
            LEAGUE.lower() if source == "reference-b" else LEAGUE,
            home, fixture.away, _time(2 if source == "reference-b" else 0), MARKET,
            _time(observed), _time(received), PROVENANCE,
            tuple(reversed(tuple(zip(labels, prices)))),
        )

    ember, rune, fern, moss = fixtures
    entry_prices = (
        (ember, (2.30, 3.45, 3.55), (1.91, 3.60, 4.50), (1.96, 3.58, 4.40)),
        (rune, (2.45, 3.25, 3.25), (1.74, 3.55, 5.20), (2.62, 3.35, 2.85)),
        (fern, (2.52, 3.12, 3.38), (2.35, 3.17, 3.29), None),
        (moss, (2.18, 3.38, 3.45), (2.03, 3.46, 4.10), (2.06, 3.41, 4.06)),
    )
    entry, closing = [], []
    for fixture, offered, first, second in entry_prices:
        entry.append(quote(fixture, "entry", "offer", -79, -77, offered))
        entry.append(quote(fixture, "entry", "reference-a", -81, -79, first))
        if second is not None:
            entry.append(quote(fixture, "entry", "reference-b", -83, -78, second))

    closing.extend((
        quote(ember, "close", "reference-a", -9, -8, (1.82, 3.75, 4.80)),
        quote(ember, "close", "reference-b", -8, -6, (1.86, 3.75, 4.65)),
        quote(rune, "close", "reference-a", -9, -8, (2.05, 3.50, 3.75)),
        quote(rune, "close", "reference-b", -8, -6, (2.08, 3.49, 3.71)),
        quote(fern, "close", "reference-a", -9, -8, (2.36, 3.18, 3.28)),
        quote(fern, "close", "reference-b", -8, -6, (2.32, 3.22, 3.31)),
        quote(moss, "close", "reference-a", -9, -8, (2.02, 3.49, 4.08)),
        quote(moss, "stale", "reference-b", -25, -24, (2.06, 3.45, 4.03)),
    ))
    late = (
        quote(fern, "delayed", "reference-b", -80, -70, (2.32, 3.22, 3.31)),
        replace(quote(ember, "invalid", "reference-a", -70, -69, (1.91, 3.60, 4.50)),
                selections=(("home", 1.9), ("1", 2.0), ("draw", 3.6))),
        quote(moss, "after-cutoff", "reference-b", -5, -2, (2.06, 3.45, 4.03)),
        quote(ember, "after-start", "offer", 0, 0, (2.12, 3.50, 3.90)),
    )
    return fixtures, aliases, {
        "entry-bundle": tuple(entry), "closing-bundle": tuple(closing), "audit-bundle": late,
        "empty-probe": (), "interrupted-probe": (), "low-value-probe": (),
    }


def _manifest(rows: tuple[RawQuote, ...]) -> dict[str, str]:
    return {row.id: fingerprint(asdict(row)) for row in rows}


def _plan(fixtures: tuple[Fixture, ...], aliases: dict, batches: dict) -> Plan:
    context = fingerprint({
        "schema": REPLAY_VERSION, "schedule": [asdict(fixture) for fixture in fixtures],
        "aliases": [(*key, value) for key, value in sorted(aliases.items())],
    })
    windows = (
        ("entry-bundle", 10, 15, 36, 4),
        ("closing-bundle", 20, 25, 24, 4),
        ("audit-bundle", 30, 34, 12, 2),
        ("empty-probe", 35, 39, 5, 1),
        ("interrupted-probe", 40, 45, 9, 3),
        ("low-value-probe", 50, 55, 1, 2),
    )
    return Plan(14, context, tuple(
        Work(id, id, opens, expires, value, ceiling,
             fingerprint([asdict(row) for row in batches[id]]))
        for id, opens, expires, value, ceiling in windows
    ))


def replay(path: Path) -> dict:
    fixtures, aliases, batches = build_tape()
    plan = _plan(fixtures, aliases, batches)
    if fingerprint(plan.document()) != TAPE_AUTHORITY:
        raise EvidenceError("bundled tape does not match its published fingerprint")
    ledger = Ledger(path, plan)

    # Fixed scenario for this tape. Actual charges below are synthetic units.
    charges = {"entry-bundle": 3, "closing-bundle": 4, "audit-bundle": 1, "empty-probe": 0}
    for work in plan.allocation()[0]:
        state = ledger.state(work.id)
        if state == "PLANNED":
            claim = ledger.claim(work.id, work.opens)
            if work.id in charges:
                ledger.simulate_once(claim, charges[work.id], delivers=bool(batches[work.id]))
        # Reopen after the receipt boundary to exercise durable reconciliation.
        ledger = Ledger(path, plan)
        if ledger.recover(work.id) == "UNKNOWN":
            break

    acquisition = ledger.snapshot()
    delivered = {
        id: batches[id] for id, record in acquisition["work"].items()
        if record["state"] == "SETTLED" and record["receipt"]["payload"] is not None
    }
    rows = tuple(row for batch in delivered.values() for row in batch)
    expected = {id: digest for batch in delivered.values() for id, digest in _manifest(batch).items()}
    quotes, rejected = ingest(rows, fixtures, aliases, expected)
    cutoffs = {utc(value) for fixture in fixtures for value in (fixture.decision, fixture.close)}
    available = {
        cutoff: ingest(rows, fixtures, aliases, expected, cutoff=cutoff)[0] for cutoff in cutoffs
    }
    report = {
        "edition": REPLAY_VERSION, "acquisition": acquisition,
        "evidence": {"accepted": len(quotes), "rejected": rejected},
        "fixtures": [
            evaluate(fixture, available[utc(fixture.decision)], available[utc(fixture.close)])
            for fixture in fixtures
        ],
    }
    ledger.store_replay({
        id: [{"raw": asdict(row), "disposition": rejected.get(row.id, "accepted")} for row in batch]
        for id, batch in delivered.items()
    }, report)
    return report
