from dataclasses import asdict, replace
from datetime import timedelta
import unittest

from sharp_market.demo import build_tape
from sharp_market.evidence import EvidenceError, as_of, devig, fingerprint, ingest, normalize, utc


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.fixtures, self.aliases, batches = build_tape()
        self.raw = batches["entry-bundle"][2]

    def ingest(self, rows, *, cutoff=None, expected=None):
        if expected is None:
            expected = {raw.id: fingerprint(asdict(raw)) for raw in rows}
        return ingest(tuple(rows), self.fixtures, self.aliases, expected, cutoff=cutoff)

    def test_alias_case_clock_offset_and_reordered_team_prices(self):
        quote = normalize(self.raw, self.fixtures, self.aliases)
        self.assertEqual((quote.fixture, quote.prices), ("ember", (1.96, 3.58, 4.4)))
        moved = replace(self.raw, kickoff="2042-04-06T20:02:00+02:00")
        self.assertEqual(normalize(moved, self.fixtures, self.aliases), quote)

    def test_rejects_unknown_alias_and_reversed_sides(self):
        for raw in (replace(self.raw, home="crooked"),
                    replace(self.raw, home=self.raw.away, away=self.raw.home)):
            with self.subTest(raw=raw), self.assertRaisesRegex(EvidenceError, "unmatched"):
                normalize(raw, self.fixtures, self.aliases)

    def test_requires_unique_fixture_and_respects_time_tolerance(self):
        twin = replace(self.fixtures[0], id="other")
        with self.assertRaisesRegex(EvidenceError, "ambiguous"):
            normalize(self.raw, (*self.fixtures, twin), self.aliases)
        far = replace(self.raw, kickoff="2042-04-06T18:04:00Z")
        with self.assertRaisesRegex(EvidenceError, "unmatched"):
            normalize(far, self.fixtures, self.aliases)
        with self.assertRaisesRegex(EvidenceError, "unique"):
            ingest((), (self.fixtures[0], self.fixtures[0]), {}, {})

    def test_rejects_duplicate_missing_extra_and_unknown_outcomes(self):
        for selections in (
            (("1", 2), ("home", 2), ("x", 3)),
            (("1", 2), ("x", 3)),
            (("1", 2), ("x", 3), ("2", 4), ("extra", 5)),
            (("1", 2), ("x", 3), ("visitor", 4)),
        ):
            with self.subTest(selections=selections), self.assertRaises(EvidenceError):
                normalize(replace(self.raw, selections=selections), self.fixtures, self.aliases)

    def test_de_vig_and_invalid_prices(self):
        result = devig((2, 4, 4))
        self.assertEqual(result, (0.5, 0.25, 0.25))
        self.assertAlmostEqual(sum(devig((1.91, 3.6, 4.5))), 1)
        for invalid in (True, 0, 1, 1001, float("nan"), float("inf"), "1.85"):
            with self.subTest(invalid=invalid), self.assertRaises(EvidenceError):
                devig((invalid, 4, 4))
        with self.assertRaises(EvidenceError):
            devig((2, 3))

    def test_requires_market_and_synthetic_provenance(self):
        changes = ({"source": "alien"}, {"provenance": "unknown"}, {"market": "football/half"},
                   {"event": ""}, {"id": ""})
        for change in changes:
            with self.subTest(change=change), self.assertRaises(EvidenceError):
                normalize(replace(self.raw, **change), self.fixtures, self.aliases)

    def test_rejects_naive_impossible_inverted_and_kickoff_clocks(self):
        for time in ("2042-04-06T12:00:00", "2042-02-30T00:00:00Z", ""):
            with self.subTest(time=time), self.assertRaises(EvidenceError):
                utc(time)
        for time in ("2042-04-06T16:00:00Z", self.fixtures[0].kickoff):
            with self.subTest(time=time), self.assertRaisesRegex(EvidenceError, "ordering"):
                normalize(replace(self.raw, received=time), self.fixtures, self.aliases)

    def test_as_of_receipt_boundary_and_freshness(self):
        quote = normalize(self.raw, self.fixtures, self.aliases)
        age = quote.received - quote.observed
        self.assertIs(as_of([quote], "ember", "reference-b", quote.received, age), quote)
        self.assertIsNone(as_of([quote], "ember", "reference-b",
                                quote.received - timedelta(seconds=1), age))
        self.assertIsNone(as_of([quote], "ember", "reference-b",
                                quote.received + timedelta(seconds=1), age))

    def test_manifest_rejects_mutated_missing_unlisted_and_repeated_evidence(self):
        expected = {self.raw.id: fingerprint(asdict(self.raw)), "missing": "0" * 64}
        new = replace(self.raw, id="unlisted")
        changed = replace(self.raw, event="other")
        result, rejected = self.ingest((changed, new), expected=expected)
        self.assertEqual(result, [])
        self.assertEqual(rejected, {self.raw.id: "manifest fingerprint mismatch",
                                    "missing": "missing manifest evidence",
                                    "unlisted": "evidence absent from manifest"})
        self.assertEqual(self.ingest((self.raw, self.raw))[1][self.raw.id], "duplicate evidence ID")

    def test_duplicate_observation_clock_cannot_win_by_input_order(self):
        duplicate = replace(self.raw, id="other")
        quotes, rejected = self.ingest((duplicate, self.raw))
        self.assertEqual(quotes, [])
        self.assertEqual(set(rejected.values()), {"conflicting source observation clock"})

    def test_conflicting_source_id_across_fixtures_quarantines_both(self):
        _, _, batches = build_tape()
        other = replace(batches["entry-bundle"][5], event=self.raw.event)
        quotes, rejected = self.ingest((self.raw, other))
        self.assertEqual(quotes, [])
        self.assertEqual(set(rejected.values()), {"conflicting source event mapping"})

    def test_later_mapping_conflict_cannot_rewrite_earlier_decision(self):
        later = replace(self.raw, id="later", event="different",
                        observed="2042-04-06T17:00:00Z", received="2042-04-06T17:01:00Z")
        quotes, rejected = self.ingest((later, self.raw), cutoff=utc(self.fixtures[0].decision))
        self.assertEqual([quote.id for quote in quotes], [self.raw.id])
        self.assertEqual(rejected, {})
        self.assertEqual(self.ingest((later, self.raw))[0], [])
