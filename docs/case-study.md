# Winner Edge technical case study

## The research problem

Can a research system repeatedly identify pre-match prices from Winner that imply positive expected value against competitive international markets? Winner is the sportsbook brand of the Israel Sports Betting Board, Israel’s sole authorized sports betting operator. The hypothesis is that Winner and the international markets can incorporate information at different speeds or price the same outcome differently. Two sharp references offer a way to estimate a fair price and check whether the discrepancy survives a second estimate. [Israel Sports Betting Board report, §§1.5–1.6](https://www.gov.il/BlobFolder/dynamiccollectorresultitem/corporations-financial-reports-124/he/corporations-financial-reports_corporations-financial-reports-124.pdf#page=4)

## From hypothesis to operational research

The private pipeline automates pre-match quote collection and reconciliation, pairs references to estimate fair probabilities, and evaluates Winner offers for estimated EV and downside risk. Paper tracking groups successive observations into opportunity episodes and uses closing-line value (CLV) to examine how price and reference probability move after entry. This separates a one-off discrepancy from one that persists across observations.

The engineering problem is to make each observation defensible after the fact. That requires a confirmed fixture and market match, a record of what was available at decision time, and a budget-aware acquisition plan that can recover safely after interruption. A missing or ambiguous observation can change which conclusions the evidence supports.

Private paper tracking has recorded estimated positive-EV discrepancies across multiple opportunity episodes and documented a case of favorable reference CLV. That closing comparison is an observation about an individual paper opportunity. Assessing repeatable performance would require a defined sample, adequate closing coverage and executable prices.

## What the public replay demonstrates

The public edition was authored independently for offline use. Its implementation, tests, fixtures, quotes, model settings and acquisition scenarios are self-contained. The example follows four synthetic regulation-time football markets through a decision cutoff, a separate closing cutoff and an interrupted collection run. [Run the replay](../README.md#run-the-replay)

### Reconstruct both market views

Each home, draw and away (1X2) quote carries a source and event ID, competition, ordered participants, kickoff, observation time, receipt time and three prices. Source-specific aliases reconcile invented team names within a three-minute kickoff tolerance. Ambiguous matches, swapped identities, repeat observation ticks and conflicting source mappings are rejected. Digests bind accepted payloads to the frozen work, and the replay records evidence IDs and rejection reasons.

At each cutoff, the replay checks conflicts using the evidence received by that time. A later conflict can affect the closing view or the full-tape audit. The decision remains reproducible from its earlier evidence set. Entry quotes must be observed within 35 minutes of the decision, closing quotes within 12 minutes of close, and both views require receipt by the corresponding cutoff. These are invented settings for the example.

### Measure estimated edge and uncertainty

For decimal odds `oᵢ`, proportional de-vig calculates `pᵢ = (1/oᵢ) / Σⱼ(1/oⱼ)` for each reference. The two estimates are averaged with equal weights. They agree when the largest outcome-level probability difference across 1X2 is at most 4.5 percentage points and the observation clocks are at most eight minutes apart. Both per-reference EV values and the midpoint EV use `p × offered_price − 1`.

For Quarter Kelly (QK), the replay stresses the midpoint by subtracting a synthetic probability haircut of 1.2 percentage points, 0.4 points per hour to kickoff for up to five hours, and half the outcome-specific reference gap. It floors the stressed probability at zero. Full Kelly is the positive part of `stressed_EV / (offered_price − 1)`. The score uses one quarter of that fraction, capped at 2.5%, with a score of zero whenever the references fail the agreement check. The replay also evaluates hypothetical binary log growth at that fraction. Each outcome is stressed independently, so the stressed probabilities do not form a joint distribution.

### Compare with the close

The offline replay defines CLV as `entry_price × closing_fair_probability − 1`, with fair probability taken from an agreed reference pair at close. Ember’s home price retains positive EV after stress, while Rune’s reference disagreement forces QK to zero despite positive midpoint EV. Moss’s home EV turns negative under stress and its close is missing a fresh second reference. Fern has a measurable close even though its entry reference pair is incomplete.

### Schedule collection and recover from interruption

The planner ranks candidate windows by invented value per unit, then deadline and stable ID. A greedy allocation fits charge ceilings within one fixed budget and freezes the resulting schedule and payload fingerprints.

The SQLite path commits a claim and reservation before the simulator can write a receipt in a separate transaction. Recovery validates the receipt against the work ID, frozen plan, claim tick, charge ceiling and expected payload. A receipt persisted before interruption can be settled once. When the stopped worker leaves no durable receipt, the claim becomes `UNKNOWN`, retains its ceiling and blocks subsequent claims. The simulator cannot recover evidence that was never recorded, so the replay preserves that gap. Unit tests cover both restart boundaries and competing attempts to claim the same slot.

The simulation clock schedules retrieval from a sealed tape. Market observation and receipt clocks determine what the historical analysis may use. The setup exercises one frozen plan, one local simulator and one SQLite journal.

## Verification boundaries

The replay demonstrates how the system reconstructs decisions from eligible evidence, records missing coverage and recovers from a simulated interruption. It uses invented prices and settings and runs without live feeds or wager execution. Real-world opportunity frequency, execution and returns are outside the scope of this replay. [Tests and CI](../README.md#tests-and-ci)
