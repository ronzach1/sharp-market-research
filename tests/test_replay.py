from contextlib import closing
from dataclasses import replace
from pathlib import Path
import json
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from sharp_market.demo import _plan, build_tape, replay
from sharp_market.evidence import EvidenceError, fingerprint, json_text
from sharp_market.ledger import Ledger


class ReplayTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.path = self.folder / "journal.sqlite3"

    def test_documented_results_and_no_lookahead(self):
        report = replay(self.path)
        ember, rune, fern, moss = report["fixtures"]
        home = ember["outcomes"]["home"]
        self.assertEqual(ember["entry_status"], "agreement")
        self.assertAlmostEqual(home["valuation"]["midpoint_ev"], 0.1653, places=4)
        self.assertAlmostEqual(home["valuation"]["quarter_kelly"], 0.0221, places=4)
        self.assertAlmostEqual(home["clv"], 0.2233, places=4)
        self.assertEqual(rune["entry_status"], "reference_disagreement")
        self.assertGreater(rune["outcomes"]["home"]["valuation"]["midpoint_ev"], 0)
        self.assertEqual(rune["outcomes"]["home"]["valuation"]["quarter_kelly"], 0)
        self.assertEqual(fern["entry_status"], "missing_reference")
        self.assertNotIn("reference-b", fern["entry_evidence"])
        self.assertIsNone(fern["outcomes"]["home"]["valuation"])
        self.assertEqual(moss["closing_status"], "missing_reference")
        self.assertNotIn("reference-b", moss["closing_evidence"])
        self.assertIsNone(moss["outcomes"]["home"]["clv"])
        self.assertEqual(report["evidence"]["accepted"], 21)
        self.assertEqual(set(report["evidence"]["rejected"]),
                         {"ember-invalid-reference-a", "ember-after-start-offer"})

    def test_fresh_and_restarted_reports_are_byte_identical(self):
        first = json_text(replay(self.path))
        self.assertEqual(json_text(replay(self.path)), first)
        self.assertEqual(json_text(replay(self.folder / "fresh.sqlite3")), first)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(db.execute("SELECT count(*) FROM evidence").fetchone()[0], 23)
            self.assertEqual(db.execute("SELECT digest, document FROM reports").fetchall(),
                             [(fingerprint(json.loads(first)), first)])
        result = json.loads(first)["acquisition"]
        self.assertEqual(result["units"], {"budget": 14, "charged": 8, "reserved": 3, "unencumbered": 3})
        self.assertEqual(result["plan"]["deferred"], ["low-value-probe"])

    def test_restart_resumes_claim_with_durable_receipt(self):
        fixtures, aliases, batches = build_tape()
        ledger = Ledger(self.path, _plan(fixtures, aliases, batches))
        claim = ledger.claim("entry-bundle", 10)
        ledger.simulate_once(claim, 3, delivers=True)
        result = replay(self.path)
        self.assertEqual(json_text(result), json_text(replay(self.folder / "fresh.sqlite3")))

    def test_restart_without_receipt_preserves_gap_and_stops_new_work(self):
        fixtures, aliases, batches = build_tape()
        Ledger(self.path, _plan(fixtures, aliases, batches)).claim("entry-bundle", 10)
        result = replay(self.path)
        acquisition = result["acquisition"]
        self.assertEqual(acquisition["work"]["entry-bundle"]["state"], "UNKNOWN")
        self.assertEqual(acquisition["work"]["closing-bundle"]["state"], "PLANNED")
        self.assertEqual(acquisition["units"]["reserved"], 4)
        self.assertEqual(result["evidence"]["accepted"], 0)
        self.assertTrue(all(item["entry_status"] == "missing_offer" for item in result["fixtures"]))
        self.assertEqual(replay(self.path), result)

    def test_modified_bundled_tape_is_rejected_before_creating_database(self):
        fixtures, aliases, batches = build_tape()
        first, *rest = batches["entry-bundle"]
        batches["entry-bundle"] = (replace(first, event="modified"), *rest)
        with patch("sharp_market.demo.build_tape", return_value=(fixtures, aliases, batches)):
            with self.assertRaisesRegex(EvidenceError, "published fingerprint"):
                replay(self.path)
        self.assertFalse(self.path.exists())

    def test_module_entry_point_and_foreign_file_error(self):
        command = [sys.executable, "-m", "sharp_market", "--db", str(self.path)]
        normal = subprocess.run([*command, "--json"], text=True, capture_output=True, check=True)
        self.assertEqual(json.loads(normal.stdout)["edition"], "synthetic-replay/v1")
        other = self.folder / "foreign.txt"
        other.write_bytes(b"foreign content")
        failed = subprocess.run([sys.executable, "-m", "sharp_market", "--db", str(other)],
                                text=True, capture_output=True)
        self.assertEqual(failed.returncode, 2)
        self.assertIn("Replay stopped:", failed.stderr)
        self.assertEqual(other.read_bytes(), b"foreign content")
