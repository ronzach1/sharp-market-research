from dataclasses import replace
from datetime import timedelta
import math
import unittest

from sharp_market.demo import build_tape
from sharp_market.evidence import normalize
from sharp_market.research import evaluate, expected_value, quarter_kelly


class ResearchTests(unittest.TestCase):
    def setUp(self):
        fixtures, aliases, batches = build_tape()
        self.fixture = fixtures[0]
        self.entry = [normalize(raw, fixtures, aliases) for raw in batches["entry-bundle"][:3]]
        self.closing = [normalize(raw, fixtures, aliases) for raw in batches["closing-bundle"][:2]]

    def test_binary_ev_and_quarter_kelly_formula(self):
        self.assertAlmostEqual(expected_value(0.52, 2), 0.04)
        score = quarter_kelly(0.54, 2, 0.01, 1, True)
        self.assertAlmostEqual(score["haircut"], 0.021)
        self.assertAlmostEqual(score["stressed_probability"], 0.519)
        self.assertAlmostEqual(score["stressed_ev"], 0.038)
        self.assertAlmostEqual(score["quarter_kelly"], 0.0095)
        fraction = score["quarter_kelly"]
        expected = 0.519 * math.log(1 + fraction) + 0.481 * math.log(1 - fraction)
        self.assertAlmostEqual(score["stressed_log_growth"], expected)

    def test_qk_blocks_disagreement_and_stressed_negative_ev_and_caps_large_edge(self):
        self.assertEqual(quarter_kelly(0.75, 3, 0.15, 1, False)["quarter_kelly"], 0)
        self.assertEqual(quarter_kelly(0.51, 2, 0.01, 1, True)["quarter_kelly"], 0)
        self.assertAlmostEqual(quarter_kelly(0.75, 3, 0.01, 1, True)["quarter_kelly"], 0.025)
        self.assertGreater(quarter_kelly(0.55, 2, 0.02, 4, True)["haircut"],
                           quarter_kelly(0.55, 2, 0.01, 1, True)["haircut"])

    def test_qk_invalid_domain(self):
        for args in ((1, 2, 0, 1, True), (0.5, 1, 0, 1, True), (0.5, 2, -1, 1, True),
                     (0.5, 2, 0, -1, True), (0.5, 2, 0, math.inf, True)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                quarter_kelly(*args)

    def test_clv_uses_independent_closing_window_and_fair_prices(self):
        result = evaluate(self.fixture, self.entry, self.closing)
        self.assertEqual(result["entry_status"], "agreement")
        self.assertEqual(result["closing_status"], "agreement")
        self.assertEqual(set(result["outcomes"]), {"home", "draw", "away"})
        home = result["outcomes"]["home"]
        closing_a, closing_b = result["closing_fair"].values()
        self.assertAlmostEqual(home["clv"], 2.30 * (closing_a["home"] + closing_b["home"]) / 2 - 1)
        self.assertGreater(home["clv"], home["valuation"]["midpoint_ev"])
        adverse = result["outcomes"]["away"]
        self.assertLess(adverse["clv"], 0)
        self.assertEqual(adverse["valuation"]["quarter_kelly"], 0)

    def test_no_fallback_when_references_are_missing_or_out_of_sync(self):
        out_of_sync = replace(self.entry[-1], observed=self.entry[-1].observed - timedelta(minutes=10))
        result = evaluate(self.fixture, [*self.entry[:2], out_of_sync], self.closing[:1])
        self.assertEqual(result["entry_status"], "reference_clock_gap")
        self.assertEqual(result["closing_status"], "missing_reference")
        self.assertEqual(result["outcomes"]["home"]["valuation"]["quarter_kelly"], 0)
        self.assertIsNone(result["outcomes"]["home"]["clv"])
        missing = evaluate(self.fixture, self.entry[:2], self.closing)
        self.assertEqual(missing["entry_status"], "missing_reference")
        self.assertIsNone(missing["outcomes"]["home"]["valuation"])
        absent = evaluate(self.fixture, self.entry[1:], self.closing)
        self.assertEqual(absent["entry_status"], "missing_offer")
        self.assertEqual(absent["outcomes"], {})

    def test_closing_disagreement_withholds_clv(self):
        divergent = replace(self.closing[-1], prices=(5, 4, 1.65))
        report = evaluate(self.fixture, self.entry, [self.closing[0], divergent])
        self.assertEqual(report["closing_status"], "reference_disagreement")
        self.assertIsNone(report["outcomes"]["home"]["clv"])
