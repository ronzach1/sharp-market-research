from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest

from sharp_market.evidence import fingerprint
from sharp_market.ledger import AuthorityError, Ledger, Plan, Work


class LedgerTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "ledger.sqlite3"
        self.payload = [{"id": "invented-id"}]
        self.first = Work("first", "entry", 4, 10, 20, 3, fingerprint(self.payload))
        self.second = Work("second", "close", 8, 15, 10, 2, fingerprint([]))
        self.deferred = Work("deferred", "optional", 12, 17, 1, 2, fingerprint([]))
        self.plan = Plan(5, fingerprint("test context"), (self.first, self.second, self.deferred))

    def test_plan_uses_stable_rank_and_frozen_budget(self):
        funded, deferred = self.plan.allocation()
        self.assertEqual(funded, (self.first, self.second))
        self.assertEqual(deferred, ("deferred",))
        changed_order = replace(self.plan, candidates=tuple(reversed(self.plan.candidates)))
        self.assertEqual(Ledger(self.path, self.plan).digest, Ledger(self.path, changed_order).digest)
        with self.assertRaisesRegex(AuthorityError, "different frozen plan"):
            Ledger(self.path, replace(self.plan, budget=6))

    def test_plan_validates_types_windows_and_duplicate_slots(self):
        for changes in ({"slot": "x y"}, {"ceiling": True}, {"ceiling": -1}, {"opens": 10},
                        {"expires": 1}, {"payload": "bad"}, {"value": 0}):
            with self.subTest(changes=changes), self.assertRaises(AuthorityError):
                replace(self.first, **changes)
        with self.assertRaisesRegex(AuthorityError, "duplicate"):
            replace(self.plan, candidates=(self.first, replace(self.second, slot="entry")))
        with self.assertRaisesRegex(AuthorityError, "duplicate"):
            replace(self.plan, candidates=(self.first, replace(self.second, id="first")))
        with self.assertRaises(AuthorityError):
            replace(self.plan, budget=False)

    def test_claim_rejects_unauthorized_and_early_or_expired_work(self):
        ledger = Ledger(self.path, self.plan)
        with self.assertRaisesRegex(AuthorityError, "outside frozen schedule"):
            ledger.claim("deferred", 12)
        for tick in (3, 10, True):
            with self.subTest(tick=tick), self.assertRaisesRegex(AuthorityError, "window"):
                ledger.claim("first", tick)
        self.assertEqual(ledger.snapshot()["journal"], [])
        self.assertEqual(ledger.state("first"), "PLANNED")

    def test_clock_cannot_move_backwards_after_settlement(self):
        ledger = Ledger(self.path, self.plan)
        claim = ledger.claim("second", 9)
        ledger.simulate_once(claim, 0, delivers=False)
        ledger.recover("second")
        with self.assertRaisesRegex(AuthorityError, "backwards"):
            ledger.claim("first", 8)

    def test_restart_recovers_saved_receipt_once_and_releases_reserve(self):
        ledger = Ledger(self.path, self.plan)
        claim = ledger.claim("first", 4)
        ledger.simulate_once(claim, 2, delivers=True)
        self.assertEqual(ledger.snapshot()["units"],
                         {"budget": 5, "charged": 0, "reserved": 3, "unencumbered": 2})
        with self.assertRaisesRegex(AuthorityError, "fresh claim"):
            ledger.simulate_once(claim, 2, delivers=True)
        restarted = Ledger(self.path, self.plan)
        self.assertEqual(restarted.recover("first"), "SETTLED")
        self.assertEqual(restarted.recover("first"), "SETTLED")
        summary = restarted.snapshot()
        self.assertEqual([row["state"] for row in summary["journal"]], ["CLAIMED", "SETTLED"])
        self.assertEqual(summary["units"],
                         {"budget": 5, "charged": 2, "reserved": 0, "unencumbered": 3})
        self.assertEqual(summary["work"]["first"]["receipt"]["payload"], self.first.payload)

    def test_interrupted_claim_is_durable_unknown_and_freezes_new_claims(self):
        claim = Ledger(self.path, self.plan).claim("first", 4)
        restarted = Ledger(self.path, self.plan)
        self.assertEqual(restarted.recover("first"), "UNKNOWN")
        self.assertEqual(restarted.recover("first"), "UNKNOWN")
        with self.assertRaisesRegex(AuthorityError, "already claimed"):
            restarted.claim("first", 5)
        with self.assertRaisesRegex(AuthorityError, "resolve outstanding"):
            restarted.claim("second", 8)
        with self.assertRaisesRegex(AuthorityError, "fresh claim"):
            restarted.simulate_once(claim, 2, delivers=True)
        self.assertEqual(restarted.snapshot()["units"]["reserved"], 3)
        self.assertEqual(restarted.snapshot()["units"]["charged"], 0)
        self.assertEqual([r["state"] for r in restarted.snapshot()["journal"]], ["CLAIMED", "UNKNOWN"])

    def test_zero_charge_requires_a_receipt_and_cannot_supply_missing_payload(self):
        ledger = Ledger(self.path, self.plan)
        claim = ledger.claim("first", 4)
        ledger.simulate_once(claim, 0, delivers=False)
        self.assertEqual(ledger.recover("first"), "SETTLED")
        self.assertEqual(ledger.snapshot()["units"]["unencumbered"], 5)
        self.assertIsNone(ledger.snapshot()["work"]["first"]["receipt"]["payload"])
        with self.assertRaisesRegex(AuthorityError, "settled matching payload"):
            ledger.store_replay({"first": [{"raw": self.payload[0], "disposition": "accepted"}]}, {})

    def test_invalid_charge_and_claim_binding_roll_back(self):
        ledger = Ledger(self.path, self.plan)
        claim = ledger.claim("first", 4)
        for amount in (-1, 4, True):
            with self.subTest(amount=amount), self.assertRaisesRegex(AuthorityError, "ceiling"):
                ledger.simulate_once(claim, amount, delivers=True)
        for forged in (replace(claim, tick=5), replace(claim, authority="0" * 64)):
            with self.subTest(forged=forged), self.assertRaisesRegex(AuthorityError, "match frozen"):
                ledger.simulate_once(forged, 2, delivers=True)
        self.assertIsNone(ledger.snapshot()["work"]["first"]["receipt"])
        self.assertEqual(ledger.recover("first"), "UNKNOWN")

    def test_changed_receipt_cannot_be_reconciled(self):
        ledger = Ledger(self.path, self.plan)
        claim = ledger.claim("first", 4)
        ledger.simulate_once(claim, 2, delivers=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE receipts SET charged=1 WHERE id='first'")
        with self.assertRaisesRegex(AuthorityError, "binding or fingerprint"):
            Ledger(self.path, self.plan).recover("first")
        self.assertEqual(ledger.state("first"), "CLAIMED")

    def test_payload_binding_is_checked_before_evidence_write(self):
        ledger = Ledger(self.path, self.plan)
        claim = ledger.claim("first", 4)
        ledger.simulate_once(claim, 2, delivers=True)
        ledger.recover("first")
        with self.assertRaisesRegex(AuthorityError, "settled matching payload"):
            ledger.store_replay({"first": [{"raw": {"id": "other"}, "disposition": "accepted"}]}, {})
        ledger.store_replay({"first": [{"raw": self.payload[0], "disposition": "accepted"}]}, {"ok": True})
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT id FROM evidence").fetchall(), [("invented-id",)])
            self.assertEqual(db.execute("SELECT count(*) FROM reports").fetchone()[0], 1)

    def test_refuses_to_initialize_over_an_unrelated_database(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE other (record TEXT)")
        with self.assertRaisesRegex(AuthorityError, "another application"):
            Ledger(self.path, self.plan)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT name FROM sqlite_schema").fetchall(), [("other",)])

    def test_parallel_workers_can_claim_a_slot_only_once(self):
        start = Barrier(2)

        def race() -> bool:
            start.wait(timeout=5)
            ledger = Ledger(self.path, self.plan)
            try:
                ledger.claim("first", 4)
            except AuthorityError as exc:
                self.assertIn("already claimed", str(exc))
                return False
            return True

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: race(), range(2)))
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual(Ledger(self.path, self.plan).snapshot()["units"]["reserved"], 3)
