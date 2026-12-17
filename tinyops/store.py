"""A private, local SQLite queue with immutable messages and receipts."""
from contextlib import closing, contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3

from .common import Problem, data, valid_key

CLI_LANES = ("codex", "claude-cli")
LANES = CLI_LANES
_KINDS = ("inbox", "claims", "results")


def _check(lane, kind="inbox", key="any"):
    if lane not in LANES or kind not in _KINDS or not valid_key(key):
        raise Problem("invalid_queue_address")


class Store:
    """Use one short transaction per operation. No lock spans a model call."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.path.touch(mode=0o600, exist_ok=True)
        with self._db() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS jobs (
                    position INTEGER PRIMARY KEY,
                    lane TEXT NOT NULL,
                    id TEXT NOT NULL,
                    sha TEXT NOT NULL,
                    inbox BLOB NOT NULL,
                    claims BLOB,
                    results BLOB,
                    UNIQUE(lane, id)
                )
            """)
            db.execute("""
                CREATE INDEX IF NOT EXISTS waiting ON jobs(lane, position)
                WHERE claims IS NULL AND results IS NULL
            """)

    @contextmanager
    def _db(self):
        try:
            with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
                yield db
        except sqlite3.Error:
            raise Problem("store_error") from None

    def create(self, lane, kind, key, obj) -> bool:
        """First writer wins. A byte-identical retry also succeeds."""
        _check(lane, kind, key)
        if not isinstance(obj, dict):
            raise Problem("invalid_record")
        try:
            raw = data(obj)
        except (TypeError, ValueError, RecursionError):
            raise Problem("invalid_record") from None
        with self._db() as db:
            if kind == "inbox":
                result = db.execute(
                    "INSERT INTO jobs(lane,id,sha,inbox) VALUES(?,?,?,?) "
                    "ON CONFLICT(lane,id) DO NOTHING",
                    (lane, key, hashlib.sha256(raw).hexdigest(), raw),
                )
            else:
                # The column name is restricted to the fixed names in _KINDS.
                result = db.execute(
                    f"UPDATE jobs SET {kind}=? WHERE lane=? AND id=? AND {kind} IS NULL",
                    (raw, lane, key),
                )
            if result.rowcount == 1:
                return True
            old = db.execute(f"SELECT {kind} FROM jobs WHERE lane=? AND id=?", (lane, key)).fetchone()
            if old is None:
                raise Problem("not_found")
            return old[0] == raw

    def _raw(self, lane, kind, key):
        _check(lane, kind, key)
        with self._db() as db:
            row = db.execute(f"SELECT {kind} FROM jobs WHERE lane=? AND id=?", (lane, key)).fetchone()
        if not row or row[0] is None:
            raise Problem("not_found")
        return row[0]

    def read(self, lane, kind, key) -> dict:
        return json.loads(self._raw(lane, kind, key))

    def read_job(self, lane, key, sha) -> dict:
        raw = self._raw(lane, "inbox", key)
        if hashlib.sha256(raw).hexdigest() != sha:
            raise Problem("job_changed")
        return json.loads(raw)

    def job_sha(self, lane, key):
        _check(lane, key=key)
        with self._db() as db:
            row = db.execute("SELECT sha FROM jobs WHERE lane=? AND id=?", (lane, key)).fetchone()
        return row[0] if row else None

    def next_job(self, lane):
        _check(lane)
        with self._db() as db:
            return db.execute(
                "SELECT id,sha FROM jobs WHERE lane=? AND claims IS NULL AND results IS NULL "
                "ORDER BY position LIMIT 1", (lane,)
            ).fetchone()

    def list_jobs(self, lane) -> dict:
        """An explicit history listing. Polls and receipt checks use indexed lookups."""
        _check(lane)
        with self._db() as db:
            return dict(db.execute("SELECT id,sha FROM jobs WHERE lane=? ORDER BY position", (lane,)))
