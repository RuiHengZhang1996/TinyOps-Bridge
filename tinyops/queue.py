"""One local worker per lane. Persist a claim before dispatching any text."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import time
import uuid

from .common import Problem, save, valid_key

TERMINAL = frozenset({
    "done", "pass", "mismatch", "invalid", "not_approved", "cli_missing",
    "cli_failed", "timeout", "id_mismatch", "local_error", "blocked",
    "uncertain", "interrupted", "auth_unverified", "session_mismatch",
    "invalid_response",
})


@contextmanager
def single(home: Path):
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (home / "worker.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Problem("worker_locked") from None
        yield


def optional(store, lane, kind, key):
    try:
        return store.read(lane, kind, key)
    except Problem as exc:
        if str(exc) != "not_found":
            raise
        return None


def receipt(store, lane, key):
    """Read a receipt only if it belongs to the current job and claim."""
    if not valid_key(key):
        raise Problem("invalid_job_id")
    sha = (store.job_sha(lane, key) if hasattr(store, "job_sha")
           else store.list_jobs(lane).get(key))
    if not sha:
        raise Problem("missing_job")
    # Read the newest record first. A worker can finish between these lookups.
    result = optional(store, lane, "results", key)
    claim = optional(store, lane, "claims", key)
    if claim is None and result is None:
        return {"state": "waiting"}
    if (not claim or claim.get("sha") != sha or not isinstance(claim.get("run"), str)
            or not re.fullmatch("[0-9a-f]{32}", claim["run"])
            or type(claim.get("started")) is not int or claim.get("state") != "running"):
        raise Problem("claim_mismatch")
    if result is None:
        return {"state": "claimed"}
    if (any(result.get(k) != claim[k] for k in ("run", "sha", "started"))
            or type(result.get("finished")) is not int
            or not isinstance(result.get("state"), str) or result["state"] not in TERMINAL):
        raise Problem("receipt_mismatch")
    return result


class Worker:
    def __init__(self, store, lane: str, home: Path, execute):
        self.store = store
        self.lane = lane
        self.path = home / "active.json"
        self.execute = execute

    def _next(self):
        if hasattr(self.store, "next_job"):
            return self.store.next_job(self.lane)
        for key, sha in self.store.list_jobs(self.lane).items():
            if optional(self.store, self.lane, "results", key) is None:
                return key, sha
        return None

    def poll(self, preflight=None):
        """Process one job or recover the sole in-flight turn under single(home)."""
        if self.path.exists():
            state = json.loads(self.path.read_bytes())
            if state["lane"] != self.lane or not valid_key(state["key"]):
                raise Problem("wrong_worker")
            key, claim = state["key"], state["claim"]
            if state["phase"] == "running":
                # A model may have received the message. Never execute it again.
                return self._finish(state, {"state": "interrupted"})
            if state["phase"] == "pending":
                return self._flush(state)
            if state["phase"] != "ready":
                raise Problem("unknown_phase")
        else:
            item = self._next()
            if item is None:
                return None
            key, sha = item
            if not valid_key(key):
                raise Problem("invalid_job_id")
            claim = {"run": uuid.uuid4().hex, "sha": sha, "state": "running",
                     "started": int(time.time())}
            state = {"lane": self.lane, "key": key, "phase": "ready", "claim": claim}

        if optional(self.store, self.lane, "results", key) is not None:
            self.path.unlink(missing_ok=True)
            return key, "already_settled"
        job = self.store.read_job(self.lane, key, claim["sha"])
        if preflight:
            preflight()
        save(self.path, state)
        if not self.store.create(self.lane, "claims", key, claim):
            self.path.unlink()
            return key, "already_claimed"
        state["phase"] = "running"
        save(self.path, state)
        return self._finish(state, self.execute(job))

    def _finish(self, state, outcome):
        state.update(phase="pending", result={**outcome, "finished": int(time.time())})
        save(self.path, state)
        return self._flush(state)

    def _flush(self, state):
        key, claim = state["key"], state["claim"]
        if self.store.read(self.lane, "claims", key) != claim:
            raise Problem("claim_mismatch")
        self.store.read_job(self.lane, key, claim["sha"])
        result = {**claim, **state["result"]}
        if not self.store.create(self.lane, "results", key, result):
            raise Problem("receipt_conflict")
        self.path.unlink()
        return key, result["state"]
