# Sharp Market Research

A quoted pre-match football price can look stale against one reference and ordinary against another. A useful research pipeline has to reconcile the fixtures, reconstruct the evidence available at the decision cutoff, and show how much of the apparent edge survives disagreement and uncertainty.

This repository runs that experiment on four invented fixtures. It pairs two reference estimates, calculates expected value (EV), measures a downside-stressed Quarter Kelly (QK) score, and compares the entry price with a separately validated close. A local acquisition simulator links every delivered quote batch to a frozen plan and a SQLite receipt.

## Run the replay

From the repository root with Python 3.11 or later, install the package into your environment:

```sh
python -m pip install .
```

Run the complete synthetic scenario with one command:

```sh
python -m sharp_market
```

The replay uses the Python standard library and a local `replay.sqlite3` database. The normal installation fetches the declared build backend if needed. With a local wheelhouse containing the pinned setuptools wheel, installation also works offline using `python -m pip install --no-index --find-links <wheelhouse> .`

Use `python -m sharp_market --db example.sqlite3 --json` for the full report, including all three outcomes, raw evidence IDs, the plan, receipts and journal transitions. Run it again with the same database to exercise restart behavior. Use a new filename for a separate run. Each database is intended for one replay runner at a time.

## What the replay produces

The CLI summarizes the home selection. Percentages are rounded to two decimal places.

| Fixture | Entry evidence | Home EV | Stressed EV | QK | Home CLV |
| --- | --- | ---: | ---: | ---: | ---: |
| Ember Vale | Agreement | +16.53% | +11.50% | 2.21% | +22.33% |
| Rune Harbor | Reference disagreement | +12.48% | −13.47% | 0.00% | +14.25% |
| Fern Causeway | Reference unavailable at entry | — | — | — | +3.22% |
| Moss Thread | Agreement | +3.98% | −0.46% | 0.00% | — |

Of 23 quote records delivered by the simulator, 21 pass full-tape validation and two are quarantined. Timestamp eligibility is checked again at each historical cutoff. Fern’s second reference arrived after the decision, and Moss lacks a fresh second reference available at the closing cutoff.

The planner funds five windows and defers the lowest-value probe. Of 14 synthetic units, 8 settle as charged, 3 remain reserved for an `UNKNOWN` claim, and 3 are unencumbered. The simulator also records an explicit zero-charge receipt and recovers saved receipts across a database reopen.

## Architecture

```mermaid
flowchart LR
    A["Invented schedule and quote tape"] --> B["Frozen acquisition plan"]
    B --> C["Durable SQLite claim"]
    C --> D["Local receipt simulator"]
    D --> E["Reconcile saved receipt"]
    C -. "No receipt after interruption" .-> U["UNKNOWN · keep reservation"]
    E --> F["Validate payload and reconcile fixtures"]
    F --> G["Decision-time EV and QK"]
    F --> H["Closing-time CLV"]
    G --> I["SQLite evidence and report"]
    H --> I
    I --> J["Terminal summary or JSON"]
```

- [Evidence](src/sharp_market/evidence.py) binds quotes to canonical fixtures by competition, ordered teams, kickoff and market. It validates evidence digests, receipt times and complete three-way prices.
- [Research](src/sharp_market/research.py) removes margin from each reference, checks agreement over the full 1X2 vector, and calculates EV, QK and CLV.
- [Acquisition](src/sharp_market/ledger.py) persists the frozen schedule, claim reservations, receipt bindings and recovery decisions, then admits only settled matching payloads.
- [Replay](src/sharp_market/demo.py) supplies the invented scenarios and persists the linked analysis for inspection.

See the [technical case study](docs/case-study.md) for the formulas, the synthetic assumptions and the verification boundaries.

## Tests

```sh
python -m unittest discover -s tests -v
```

The suite covers invalid market shapes and prices, ambiguous fixtures, cutoff leakage, disagreement, closing coverage, payload integrity, duplicate claims, and recovery before and after a receipt commits. The included GitHub Actions workflow installs and tests the package on Linux and Windows.

All fixtures, quotes, spending units and model settings are synthetic. The QK fraction is a dimensionless research output. The replay uses local files and includes no network integrations or transaction execution.
