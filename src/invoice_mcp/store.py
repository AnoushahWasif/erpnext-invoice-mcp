"""SQLite: checks, proposals, approvals, and a log that only grows."""

import hashlib
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS checks (
    id TEXT PRIMARY KEY, invoice_id TEXT NOT NULL, pdf_sha256 TEXT NOT NULL,
    fields TEXT NOT NULL, passed INTEGER NOT NULL, results TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS proposals (
    id TEXT PRIMARY KEY, invoice_id TEXT NOT NULL, invoice_key TEXT NOT NULL,
    body TEXT NOT NULL, erp_name TEXT);
CREATE TABLE IF NOT EXISTS approvals (
    proposal_id TEXT PRIMARY KEY REFERENCES proposals(id),
    statement TEXT NOT NULL, signature BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS log (
    seq INTEGER PRIMARY KEY, at TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
    detail TEXT NOT NULL, hash TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS log_no_update BEFORE UPDATE ON log
    BEGIN SELECT RAISE(ABORT, 'the log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS log_no_delete BEFORE DELETE ON log
    BEGIN SELECT RAISE(ABORT, 'the log is append-only'); END;
"""


def canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _row_hash(previous: str, seq: int, at: str, actor: str, action: str, detail: str) -> str:
    return sha256(canonical([previous, seq, at, actor, action, detail]))


class Store:
    def __init__(self, state_dir: Path):
        state_dir.mkdir(parents=True, exist_ok=True)
        self.path = state_dir / "invoices.db"
        with self.db() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def db(self) -> Iterator[sqlite3.Connection]:
        # A connection per call: tools run in worker threads, and the CLI is another process.
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            yield db
        finally:
            db.close()

    def one(self, sql: str, *args: object) -> sqlite3.Row | None:
        with self.db() as db:
            return db.execute(sql, args).fetchone()

    def all(self, sql: str, *args: object) -> list[sqlite3.Row]:
        with self.db() as db:
            return db.execute(sql, args).fetchall()

    def run(self, sql: str, *args: object) -> None:
        with self.db() as db:
            db.execute(sql, args)

    def log(self, actor: str, action: str, **detail: object) -> None:
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")  # so two writers can't chain to the same row
            last = db.execute("SELECT seq, hash FROM log ORDER BY seq DESC LIMIT 1").fetchone()
            seq, previous = (last["seq"] + 1, last["hash"]) if last else (1, "")
            at = datetime.now(UTC).isoformat(timespec="seconds")
            text = canonical(detail)
            row = (seq, at, actor, action, text)
            db.execute("INSERT INTO log VALUES (?,?,?,?,?,?)", (*row, _row_hash(previous, *row)))
            db.execute("COMMIT")

    def broken_log_row(self) -> int | None:
        """The first row that doesn't follow from the one before it, or None."""
        previous, expected = "", 1
        for r in self.all("SELECT * FROM log ORDER BY seq"):
            row = (r["seq"], r["at"], r["actor"], r["action"], r["detail"])
            if r["seq"] != expected or r["hash"] != _row_hash(previous, *row):
                return r["seq"]
            previous, expected = r["hash"], expected + 1
        return None
