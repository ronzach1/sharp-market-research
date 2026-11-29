"""Dual-reference price analysis and experimental Quarter Kelly."""

from __future__ import annotations

from datetime import timedelta
from math import isfinite, log1p

from .evidence import Fixture, OUTCOMES, Quote, SOURCES, as_of, decimal_price, devig, utc

MAX_GAP = 0.045
MAX_SKEW = timedelta(minutes=8)
ENTRY_LOOKBACK = timedelta(minutes=35)
CLOSE_LOOKBACK = timedelta(minutes=12)
EXPERIMENTAL_CAP = 0.025


def expected_value(probability: float, price: float) -> float:
    return probability * price - 1


def quarter_kelly(
    probability: float, price: float, gap: float, hours_to_start: float, agreed: bool
) -> dict:
    """Measure hypothetical log growth under a synthetic downside scenario."""
    if not (0 < probability < 1 and 0 <= gap <= 1
            and isfinite(hours_to_start) and hours_to_start >= 0 and type(agreed) is bool):
        raise ValueError("invalid Quarter Kelly inputs")
    price = decimal_price(price)
    clock_penalty = 0.004 * min(hours_to_start, 5)
    haircut = 0.012 + clock_penalty + gap / 2
    stressed = max(0.0, probability - haircut)
    adjusted_ev = expected_value(stressed, price)
    full_kelly = max(0.0, adjusted_ev / (price - 1))
    fraction = min(full_kelly / 4, EXPERIMENTAL_CAP) if agreed else 0.0
    growth = stressed * log1p(fraction * (price - 1)) + (1 - stressed) * log1p(-fraction)
    return {
        "haircut": haircut, "stressed_probability": stressed,
        "stressed_ev": adjusted_ev, "quarter_kelly": fraction,
        "stressed_log_growth": growth,
    }


def _reference_state(first: Quote | None, second: Quote | None) -> tuple[str, tuple, tuple]:
    if first is None or second is None:
        return "missing_reference", (), ()
    p, q = devig(first.prices), devig(second.prices)
    if abs(first.observed - second.observed) > MAX_SKEW:
        return "reference_clock_gap", p, q
    if max(abs(a - b) for a, b in zip(p, q)) > MAX_GAP:
        return "reference_disagreement", p, q
    return "agreement", p, q


def _selected(*quotes: Quote | None) -> dict:
    return {quote.source: quote.id for quote in quotes if quote is not None}


def evaluate(fixture: Fixture, entry_quotes: list[Quote], closing_quotes: list[Quote]) -> dict:
    decision, close = utc(fixture.decision), utc(fixture.close)
    offer, first, second = (
        as_of(entry_quotes, fixture.id, source, decision, ENTRY_LOOKBACK) for source in SOURCES
    )
    close_first, close_second = (
        as_of(closing_quotes, fixture.id, source, close, CLOSE_LOOKBACK) for source in SOURCES[1:]
    )
    entry_state, p, q = _reference_state(first, second)
    close_state, cp, cq = _reference_state(close_first, close_second)
    result = {
        "fixture": fixture.id, "decision": decision.isoformat(), "close": close.isoformat(),
        "entry_status": entry_state if offer is not None else "missing_offer",
        "closing_status": close_state,
        "entry_evidence": _selected(offer, first, second),
        "closing_evidence": _selected(close_first, close_second),
        "entry_fair": {quote.source: dict(zip(OUTCOMES, devig(quote.prices)))
                       for quote in (first, second) if quote is not None},
        "closing_fair": {quote.source: dict(zip(OUTCOMES, devig(quote.prices)))
                         for quote in (close_first, close_second) if quote is not None},
        "outcomes": {},
    }
    if offer is None:
        return result
    hours = (utc(fixture.kickoff) - decision).total_seconds() / 3600
    for i, outcome in enumerate(OUTCOMES):
        price = offer.prices[i]
        row = {"price": price, "valuation": None, "clv": None}
        if p and q:
            midpoint = (p[i] + q[i]) / 2
            gap = abs(p[i] - q[i])
            row["valuation"] = {
                "consensus_probability": midpoint, "reference_gap": gap,
                "ev_by_reference": {
                    "reference-a": expected_value(p[i], price),
                    "reference-b": expected_value(q[i], price),
                },
                "midpoint_ev": expected_value(midpoint, price),
                **quarter_kelly(midpoint, price, gap, hours, entry_state == "agreement"),
            }
        if close_state == "agreement":
            row["clv"] = expected_value((cp[i] + cq[i]) / 2, price)
        result["outcomes"][outcome] = row
    return result
