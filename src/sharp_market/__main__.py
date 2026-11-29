"""Run the bundled credential-free replay."""

from __future__ import annotations

import argparse
from pathlib import Path
import sqlite3

from .demo import replay
from .evidence import EvidenceError, json_text
from .ledger import AuthorityError


def _percent(value: float | None) -> str:
    return "—" if value is None else f"{value:+.2%}"


def _summary(report: dict) -> str:
    lines = [
        "Sharp Market Research | Synthetic football 1X2 replay",
        "",
        f"{'Fixture':<9} {'Entry status':<24} {'Home EV':>9} {'Stress EV':>10} "
        f"{'QK':>8} {'Home CLV':>10}",
        "─" * 76,
    ]
    for fixture in report["fixtures"]:
        home = fixture["outcomes"].get("home", {})
        valuation = home.get("valuation") or {}
        lines.append(
            f"{fixture['fixture']:<9} {fixture['entry_status']:<24} "
            f"{_percent(valuation.get('midpoint_ev')):>9} "
            f"{_percent(valuation.get('stressed_ev')):>10} "
            f"{_percent(valuation.get('quarter_kelly')):>8} "
            f"{_percent(home.get('clv')):>10}"
        )
    units = report["acquisition"]["units"]
    evidence = report["evidence"]
    lines.extend((
        "",
        f"Evidence: {evidence['accepted']} accepted, {len(evidence['rejected'])} quarantined.",
        f"Simulated units: {units['charged']} charged, {units['reserved']} reserved, "
        f"{units['unencumbered']} unencumbered / {units['budget']} ceiling.",
    ))
    for work, item in report["acquisition"]["work"].items():
        if item["state"] == "UNKNOWN":
            lines.append(f"Recovery: {work} is UNKNOWN and retains its reservation.")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("replay.sqlite3"),
                        help="local journal path (default: replay.sqlite3)")
    parser.add_argument("--json", action="store_true", help="print the full deterministic report")
    args = parser.parse_args()
    try:
        report = replay(args.db)
    except (AuthorityError, EvidenceError, OSError, sqlite3.Error) as exc:
        parser.exit(2, f"Replay stopped: {exc}\n")
    # ASCII JSON also works with legacy shell encodings.
    if args.json:
        print(json_text(report), end="")
    else:
        output = _summary(report)
        try:
            print(output)
        except UnicodeEncodeError:
            print(output.replace("—", "-").replace("─", "-"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
