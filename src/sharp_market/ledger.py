"""A SQLite authority and receipt journal for a purely local simulator."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass
from fractions import Fraction
from pathlib import Path
import re
import sqlite3

from .evidence import fingerprint, json_text

APPLICATION_ID = 0x534D5231
SCHEMA = (
    """CREATE TABLE authority (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        digest TEXT NOT NULL, document TEXT NOT NULL
    )""",
    """CREATE TABLE work (
        id TEXT PRIMARY KEY, slot TEXT UNIQUE NOT NULL, ceiling INTEGER NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('PLANNED','CLAIMED','UNKNOWN','SETTLED')),
        claim_tick INTEGER
    )""",
    """CREATE TABLE receipts (
        id TEXT PRIMARY KEY REFERENCES work(id), digest TEXT UNIQUE NOT NULL,
        authority TEXT NOT NULL, claim_tick INTEGER NOT NULL,
        charged INTEGER NOT NULL CHECK(charged>=0), payload TEXT
    )""",
    """CREATE TABLE journal (
        seq INTEGER PRIMARY KEY, work_id TEXT NOT NULL REFERENCES work(id),
        state TEXT NOT NULL
    )""",
    """CREATE TABLE evidence (
        id TEXT PRIMARY KEY, work_id TEXT NOT NULL REFERENCES receipts(id),
        digest TEXT NOT NULL, raw_json TEXT NOT NULL, disposition TEXT NOT NULL
    )""",
    """CREATE TABLE reports (digest TEXT PRIMARY KEY, document TEXT NOT NULL)""",
)


class AuthorityError(ValueError):
    """The simulator cannot establish authority for the requested transition."""


@dataclass(frozen=True)
class Work:
    id: str
    slot: str
    opens: int
    expires: int
    value: int
    ceiling: int
    payload: str

    def __post_init__(self) -> None:
        if not all(re.fullmatch(r"[a-z][a-z0-9-]*", key) for key in (self.id, self.slot)):
            raise AuthorityError("invalid work identity")
        for amount in (self.opens, self.expires, self.value, self.ceiling):
            if type(amount) is not int or not 0 <= amount <= 1_000_000:
                raise AuthorityError("invalid work amount")
        if self.opens >= self.expires or not self.ceiling or not self.value:
            raise AuthorityError("invalid scheduling window, value or ceiling")
        if not re.fullmatch(r"[a-f0-9]{64}", self.payload):
            raise AuthorityError("invalid payload fingerprint")


@dataclass(frozen=True)
class Plan:
    budget: int
    context: str
    candidates: tuple[Work, ...]

    def __post_init__(self) -> None:
        if type(self.budget) is not int or not 0 < self.budget <= 1_000_000:
            raise AuthorityError("invalid synthetic budget")
        if not re.fullmatch(r"[a-f0-9]{64}", self.context):
            raise AuthorityError("invalid plan context")
        for field in ("id", "slot"):
            if len({getattr(work, field) for work in self.candidates}) != len(self.candidates):
                raise AuthorityError("duplicate work ID or logical slot")

    def allocation(self) -> tuple[tuple[Work, ...], tuple[str, ...]]:
        """Greedily fund by value per unit, then deadline and stable ID."""
        ordered = sorted(self.candidates, key=lambda work: (
            -Fraction(work.value, work.ceiling), work.expires, work.id
        ))
        left, funded, deferred = self.budget, [], []
        for work in ordered:
            if work.ceiling <= left:
                funded.append(work)
                left -= work.ceiling
            else:
                deferred.append(work.id)
        return tuple(sorted(funded, key=lambda work: (work.opens, work.expires, work.id))), tuple(deferred)

    def document(self) -> dict:
        funded, deferred = self.allocation()
        return {
            "planner": "value-density/v1", "budget": self.budget, "context": self.context,
            "candidates": [asdict(work) for work in sorted(self.candidates, key=lambda work: work.id)],
            "schedule": [work.id for work in funded], "deferred": list(deferred),
        }


@dataclass(frozen=True)
class Claim:
    work_id: str
    authority: str
    tick: int


class Ledger:
    def __init__(self, path: Path, plan: Plan):
        self.path = path
        self.plan = plan
        self.funded = {work.id: work for work in plan.allocation()[0]}
        authority = plan.document()
        self.digest = fingerprint(authority)
        self.document = json_text(authority)
        with self._transaction() as db:
            app_id = db.execute("PRAGMA application_id").fetchone()[0]
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if app_id == 0 and version == 0:
                if db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
                    raise AuthorityError("existing database belongs to another application")
                for statement in SCHEMA:
                    db.execute(statement)
                db.execute(f"PRAGMA application_id = {APPLICATION_ID}")
                db.execute("PRAGMA user_version = 1")
                db.execute("INSERT INTO authority VALUES (1, ?, ?)", (self.digest, self.document))
                db.executemany(
                    "INSERT INTO work VALUES (?, ?, ?, 'PLANNED', NULL)",
                    [(work.id, work.slot, work.ceiling) for work in self.funded.values()],
                )
            elif (app_id, version) != (APPLICATION_ID, 1):
                raise AuthorityError("unsupported database identity or version")
            self._check_authority(db)

    @contextmanager
    def _transaction(self):
        db = sqlite3.connect(self.path, isolation_level=None, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        finally:
            db.close()

    def _check_authority(self, db: sqlite3.Connection) -> None:
        row = db.execute("SELECT digest, document FROM authority WHERE singleton=1").fetchone()
        if row is None or tuple(row) != (self.digest, self.document):
            raise AuthorityError("database is bound to a different frozen plan")
        actual = {
            row["id"]: (row["slot"], row["ceiling"])
            for row in db.execute("SELECT id, slot, ceiling FROM work")
        }
        expected = {work.id: (work.slot, work.ceiling) for work in self.funded.values()}
        if actual != expected:
            raise AuthorityError("ledger does not match frozen work items")

    def _work(self, db: sqlite3.Connection, work_id: str) -> sqlite3.Row:
        self._check_authority(db)
        row = db.execute("SELECT * FROM work WHERE id=?", (work_id,)).fetchone()
        if row is None:
            raise AuthorityError("work is outside frozen schedule")
        return row

    @staticmethod
    def _transition(db: sqlite3.Connection, work_id: str, state: str) -> None:
        db.execute("UPDATE work SET state=? WHERE id=?", (state, work_id))
        db.execute("INSERT INTO journal(work_id,state) VALUES (?,?)", (work_id, state))

    def state(self, work_id: str) -> str:
        with self._transaction() as db:
            return self._work(db, work_id)["state"]

    def claim(self, work_id: str, tick: int) -> Claim:
        with self._transaction() as db:
            row = self._work(db, work_id)
            work = self.funded[work_id]
            if row["state"] != "PLANNED":
                raise AuthorityError("work was already claimed")
            if type(tick) is not int or not work.opens <= tick < work.expires:
                raise AuthorityError("outside frozen scheduling window")
            if db.execute("SELECT 1 FROM work WHERE state IN ('CLAIMED','UNKNOWN')").fetchone():
                raise AuthorityError("resolve outstanding work before claiming again")
            if db.execute("SELECT 1 FROM work WHERE claim_tick > ?", (tick,)).fetchone():
                raise AuthorityError("simulation clock cannot move backwards")
            spent = self._totals(db)["charged"]
            if spent + work.ceiling > self.plan.budget:
                raise AuthorityError("insufficient simulated budget")
            db.execute("UPDATE work SET claim_tick=? WHERE id=?", (tick, work_id))
            self._transition(db, work_id, "CLAIMED")
        return Claim(work_id, self.digest, tick)

    def _receipt_document(
        self, row: sqlite3.Row, charged: int, payload: str | None
    ) -> dict:
        work = self.funded[row["id"]]
        if type(charged) is not int or not 0 <= charged <= work.ceiling:
            raise AuthorityError("simulated charge outside authorized ceiling")
        if payload is not None and payload != work.payload:
            raise AuthorityError("receipt payload outside frozen authority")
        return {"work": work.id, "authority": self.digest, "tick": row["claim_tick"],
                "charged": charged, "payload": payload}

    def simulate_once(self, claim: Claim, charged: int, *, delivers: bool) -> None:
        """Commit simulator evidence separately from the consumer's settlement."""
        if type(delivers) is not bool:
            raise AuthorityError("receipt delivery flag must be boolean")
        work_id = claim.work_id
        with self._transaction() as db:
            row = self._work(db, work_id)
            if (claim.authority, claim.tick) != (self.digest, row["claim_tick"]):
                raise AuthorityError("claim does not match frozen authority and clock")
            existing = db.execute("SELECT 1 FROM receipts WHERE id=?", (work_id,)).fetchone()
            if row["state"] != "CLAIMED" or existing is not None:
                raise AuthorityError("dispatch without a fresh claim")
            payload = self.funded[work_id].payload if delivers else None
            document = self._receipt_document(row, charged, payload)
            db.execute("INSERT INTO receipts VALUES (?, ?, ?, ?, ?, ?)", (
                work_id, fingerprint(document), self.digest, row["claim_tick"], charged, payload
            ))

    def _validated_receipt(self, db: sqlite3.Connection, row: sqlite3.Row) -> sqlite3.Row | None:
        receipt = db.execute("SELECT * FROM receipts WHERE id=?", (row["id"],)).fetchone()
        if receipt is not None:
            document = self._receipt_document(row, receipt["charged"], receipt["payload"])
            if (receipt["authority"] != self.digest or receipt["claim_tick"] != row["claim_tick"]
                    or receipt["digest"] != fingerprint(document)):
                raise AuthorityError("receipt binding or fingerprint mismatch")
        return receipt

    def recover(self, work_id: str) -> str:
        """Reconcile one claim after its simulator worker has stopped."""
        with self._transaction() as db:
            row = self._work(db, work_id)
            if row["state"] == "PLANNED":
                raise AuthorityError("work has no claim to recover")
            receipt = self._validated_receipt(db, row)
            if row["state"] == "SETTLED" and receipt is None:
                raise AuthorityError("settled work is missing its receipt")
            state = "SETTLED" if receipt is not None else "UNKNOWN"
            if row["state"] != state:
                self._transition(db, work_id, state)
            return state

    def _totals(self, db: sqlite3.Connection) -> dict:
        charged = reserved = 0
        for row in db.execute("SELECT * FROM work"):
            if row["state"] == "SETTLED":
                receipt = self._validated_receipt(db, row)
                if receipt is None:
                    raise AuthorityError("settled work is missing its receipt")
                charged += receipt["charged"]
            elif row["state"] in ("CLAIMED", "UNKNOWN"):
                reserved += row["ceiling"]
        if charged + reserved > self.plan.budget:
            raise AuthorityError("ledger exceeds frozen budget")
        return {"budget": self.plan.budget, "charged": charged, "reserved": reserved,
                "unencumbered": self.plan.budget - charged - reserved}

    def snapshot(self) -> dict:
        with self._transaction() as db:
            self._check_authority(db)
            work = {}
            for row in db.execute("SELECT * FROM work ORDER BY id"):
                receipt = self._validated_receipt(db, row)
                work[row["id"]] = {
                    "state": row["state"], "claim_tick": row["claim_tick"],
                    "receipt": dict(receipt) if receipt is not None else None,
                }
            return {
                "authority": self.digest, "plan": self.plan.document(),
                "units": self._totals(db), "work": work,
                "journal": [dict(row) for row in db.execute("SELECT * FROM journal ORDER BY seq")],
            }

    def store_replay(self, evidence: dict[str, list[dict]], report: dict) -> None:
        with self._transaction() as db:
            self._check_authority(db)
            for work_id, records in evidence.items():
                row = self._work(db, work_id)
                receipt = self._validated_receipt(db, row)
                if (row["state"] != "SETTLED" or receipt is None
                        or receipt["payload"] != fingerprint([record["raw"] for record in records])):
                    raise AuthorityError("evidence lacks a settled matching payload")
                for record in records:
                    raw = record["raw"]
                    values = (raw["id"], work_id, fingerprint(raw), json_text(raw),
                              record["disposition"])
                    db.execute("INSERT OR IGNORE INTO evidence VALUES (?, ?, ?, ?, ?)", values)
                    stored = db.execute("SELECT * FROM evidence WHERE id=?", (raw["id"],)).fetchone()
                    # A later batch can change quarantine status. Raw evidence is immutable.
                    if stored is None or tuple(stored)[:4] != values[:4]:
                        raise AuthorityError("stored evidence conflicts with replay")
                    db.execute("UPDATE evidence SET disposition=? WHERE id=?",
                               (record["disposition"], raw["id"]))
            db.execute("INSERT OR IGNORE INTO reports VALUES (?, ?)",
                       (fingerprint(report), json_text(report)))
