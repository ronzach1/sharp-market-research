# Winner Edge

**Winner Edge is a quantitative research system designed to find recurring positive expected value (EV) opportunities in pre-match prices from Winner, the sportsbook brand of Israel’s sole authorized sports betting operator.** [Israel Sports Betting Board report, §§1.5–1.6](https://www.gov.il/BlobFolder/dynamiccollectorresultitem/corporations-financial-reports-124/he/corporations-financial-reports_corporations-financial-reports-124.pdf#page=4)

The hypothesis is that Winner’s prices can lag or diverge from prices in competitive international markets often enough to produce recurring estimated edges. Sharp reference markets provide two estimates of fair probability for the same outcome. Their agreement helps test whether Winner’s offered price is above the corresponding fair price, and their closing prices provide a later benchmark.

That hypothesis became a private operational research pipeline that automatically collects quotes, reconciles fixtures and markets, evaluates opportunities, and tracks market movement after entry. It schedules data collection within a budget and preserves the evidence behind each decision. Private paper research has recorded recurring estimated positive-EV discrepancies. [Technical case study](docs/case-study.md)

This repository is an independently authored, self-contained offline portfolio edition. Its synthetic football replay demonstrates the research workflow with a local quote tape and SQLite acquisition simulator. Production code, data, calibrations and live integrations are private.

## How the offline edition works

```mermaid
flowchart LR
    A["Synthetic quote tape"] --> B["Budgeted plan and SQLite receipts"]
    B --> C["Validate quotes and reconcile fixtures"]
    C --> D["Decision cutoff · EV and Quarter Kelly"]
    C --> E["Closing cutoff · Closing-line value"]
    D --> F["Evidence-linked report"]
    E --> F
```

- **Reconstruct the decision.** Match competition, ordered teams, kickoff and market. Use only evidence received by the relevant cutoff and validate the full home, draw and away price vector. [Evidence](src/sharp_market/evidence.py)
- **Measure the estimated edge.** Remove each reference’s margin and compute EV against each reference and their midpoint. A downside-stressed Quarter Kelly (QK) score accounts for model uncertainty and reference disagreement. Closing-line value (CLV) compares the original offer with a separately validated closing consensus. [Research](src/sharp_market/research.py)
- **Control collection costs and recover deterministically.** Freeze the budgeted schedule and reserve capacity before dispatch. Reconcile matching saved receipts on restart. An interrupted claim without a receipt becomes `UNKNOWN` and retains its reservation. [Acquisition ledger](src/sharp_market/ledger.py) · [Replay](src/sharp_market/demo.py)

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

## Synthetic replay results

The CLI summarizes the home selection. Percentages are rounded to two decimal places.

| Fixture | Entry evidence | Home EV | Stressed EV | QK | Home CLV |
| --- | --- | ---: | ---: | ---: | ---: |
| Ember Vale | Agreement | +16.53% | +11.50% | 2.21% | +22.33% |
| Rune Harbor | Reference disagreement | +12.48% | −13.47% | 0.00% | +14.25% |
| Fern Causeway | Reference unavailable at entry | — | — | — | +3.22% |
| Moss Thread | Agreement | +3.98% | −0.46% | 0.00% | — |

Of 23 quote records delivered by the simulator, 21 pass full-tape validation and two are quarantined. Timestamp eligibility is checked again at each historical cutoff. Fern’s second reference arrived after the decision, and Moss lacks a fresh second reference available at the closing cutoff.

The planner funds five windows and defers the lowest-value probe. Of 14 synthetic units, 8 settle as charged, 3 remain reserved for an `UNKNOWN` claim, and 3 are unencumbered. The simulator also records an explicit zero-charge receipt and recovers saved receipts across a database reopen.

## Tests and CI

```sh
python -m unittest discover -s tests -v
```

The suite covers invalid markets and prices, ambiguous fixtures, cutoff leakage, reference disagreement, closing coverage, payload integrity, duplicate claims, and recovery before and after a receipt commits. The workflow installs the package, runs the tests, and executes a fresh replay on Linux and Windows. [GitHub Actions](https://github.com/ronzach1/winner-edge/actions/workflows/ci.yml)

## Scope and limitations

All fixtures, prices, spending units and model settings in the replay are synthetic. The QK fraction is a dimensionless research output. The replay runs locally without live feeds or wager execution. Its results demonstrate reproducibility and failure handling. Claims about persistence, executable edge or realized returns would require separate empirical evidence.
