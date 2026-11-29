# Reconstructing a football price comparison from evidence

## The research problem

An appealing headline EV can come from a mismatched fixture, an out-of-date price, or a second reference that disagrees. The replay makes these cases visible by preserving the identity and clocks of each selected quote and publishing the result of each check. Each fixture has a decision cutoff, a later closing cutoff and a kickoff.

This edition takes its research questions from a private production project. The implementation, tests, fixture identities, prices, thresholds and acquisition scenarios here were authored independently for this offline experiment. Production deployment, calibration and research results are outside the scope of this case study.

## Reconstruct both market views

The tape uses a local schema for regulation-time football 1X2. Each quote carries a source and event ID, competition, ordered participants, kickoff, observation time, receipt time and three prices. Source-specific aliases reconcile invented team names within a three-minute kickoff tolerance. Ambiguous matches, swapped identities, repeat observation ticks, and conflicting source mappings are rejected. Digests bind accepted payloads to the frozen work and the replay records evidence IDs and rejection reasons.

At each cutoff, the replay checks conflicts using the evidence received by that time. A later conflict can affect the closing view or the full-tape audit. The decision remains reproducible from its earlier evidence set. Entry quotes must be observed within 35 minutes of the decision, closing quotes within 12 minutes of close, and both views require receipt by the corresponding cutoff. These are invented settings for the example.

## Quantify agreement and uncertainty

For decimal odds `oᵢ`, proportional de-vig calculates `pᵢ = (1/oᵢ) / Σⱼ(1/oⱼ)` for each reference. The two estimates are averaged with equal weights. They agree when the largest outcome-level probability difference across 1X2 is at most 4.5 percentage points and the observation clocks are at most eight minutes apart. Both per-reference EV values and the midpoint EV use `p × offered_price − 1`.

For QK, the replay stresses the midpoint by subtracting a synthetic probability haircut of 1.2 percentage points, 0.4 points per hour to kickoff for up to five hours, and half the outcome-specific reference gap. It floors the stressed probability at zero. Full Kelly is the positive part of `stressed_EV / (offered_price − 1)`. The score uses one quarter of that fraction, capped at 2.5%, with zero exposure whenever the references fail the agreement check. It also evaluates the hypothetical binary log-growth at that fraction. The haircut is applied to each selection independently and the stressed probabilities do not form a joint distribution.

CLV uses `entry_price × closing_fair_probability − 1`, where the fair probability comes from an agreed pair at close. It measures entry price relative to the later reference consensus. In the invented examples, Ember’s home price remains positive after stress, Rune’s comparable headline edge disappears under disagreement, and Moss’s modest edge disappears under stress. Fern can have a measurable close while its entry reference pair is incomplete. The experiments establish these code paths for the tape. They do not establish predictive performance or profitability.

## Recover from an interruption

The planner ranks candidate windows by invented value per unit, then deadline and stable ID. It fits ceilings within one fixed budget and freezes the resulting schedule and payload fingerprints. It solves a reproducible greedy allocation, with no attempt to optimize future coverage.

The SQLite path commits a claim and reservation before the simulator can write a receipt in a separate transaction. Recovery validates the receipt against the work ID, frozen plan, claim tick, charge ceiling and expected payload. A receipt persisted before interruption can be settled once. When the stopped worker leaves no durable receipt, the claim becomes `UNKNOWN`, retains its ceiling and blocks subsequent claims. The simulator cannot recover evidence that was never recorded, so the replay preserves that gap. Unit tests cover both restart boundaries and competing attempts to claim the same slot.

The simulation clock schedules retrieval from a sealed tape. Market observation and receipt clocks determine what the historical analysis may use. This setup exercises one local authority, one simulator and one SQLite journal. It makes no claim about external transport or unattended operations.
