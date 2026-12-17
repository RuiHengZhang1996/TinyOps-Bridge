"""Crash and conflict coverage for the relay state machine, with no network."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from tinyops.common import Problem
from tinyops.queue import Worker, receipt, single


class Mailbox:
    """In-memory create-only files. Model failures both before and after a write."""

    def __init__(self):
        self.sha = "a" * 64
        self.files = {"inbox": {"kind": "start", "prompt": "Hello"}}
        self.offline = None
        self.lost_ack = None

    def list_jobs(self, lane):
        return {"task": self.sha} if "inbox" in self.files else {}

    def read(self, lane, kind, key):
        if kind not in self.files:
            raise Problem("not_found")
        return deepcopy(self.files[kind])

    def read_job(self, lane, key, sha):
        if sha != self.sha:
            raise Problem("job_changed")
        return self.read(lane, "inbox", key)

    def create(self, lane, kind, key, obj):
        if self.offline == kind:
            raise Problem("store_error")
        previous = self.files.setdefault(kind, deepcopy(obj))
        if self.lost_ack == kind:
            raise Problem("store_error")
        return previous == obj


class QueueStateTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.store = Mailbox()
        self.execute = Mock(return_value={"state": "done", "answer": "Hello!"})

    def poll(self, preflight=None):
        # Reconstruct the worker on every pass to exercise on-disk recovery.
        worker = Worker(self.store, "codex", self.home, self.execute)
        with single(self.home):
            return worker.poll(preflight)

    def local(self):
        return json.loads((self.home / "active.json").read_bytes())

    def status(self):
        return receipt(self.store, "codex", "task")

    def test_lock_is_exclusive_and_released(self):
        with single(self.home):
            with self.assertRaisesRegex(Problem, "worker_locked"):
                with single(self.home):
                    self.fail("a second worker entered the same lane")
            with single(self.home / "separate"):
                pass
        with single(self.home):
            pass

    def test_waiting_claimed_and_done(self):
        def dispatch(job):
            self.assertEqual(self.status(), {"state": "claimed"})
            self.assertEqual(self.local()["phase"], "running")
            self.assertEqual(job, self.store.files["inbox"])
            return {"state": "done", "answer": "Hello!"}

        self.assertEqual(self.status(), {"state": "waiting"})
        self.execute.side_effect = dispatch
        self.assertEqual(self.poll(), ("task", "done"))
        result = self.status()
        self.assertEqual(result["answer"], "Hello!")
        self.assertEqual(result["state"], "done")
        self.assertEqual(result["run"], self.store.files["claims"]["run"])
        self.assertEqual(result["sha"], self.store.sha)
        self.assertFalse((self.home / "active.json").exists())
        self.assertIsNone(self.poll())
        self.execute.assert_called_once()

    def test_blocked_preflight_does_not_claim(self):
        check = Mock(side_effect=Problem("page_not_ready"))
        with self.assertRaisesRegex(Problem, "page_not_ready"):
            self.poll(check)
        self.assertEqual(self.status(), {"state": "waiting"})
        self.execute.assert_not_called()

    def test_recover_ready_when_claim_response_was_lost(self):
        self.store.lost_ack = "claims"
        with self.assertRaisesRegex(Problem, "store_error"):
            self.poll()
        before = self.local()
        self.assertEqual(before["phase"], "ready")
        self.assertEqual(before["claim"], self.store.files["claims"])
        self.execute.assert_not_called()
        self.store.lost_ack = None
        self.assertEqual(self.poll(), ("task", "done"))
        self.assertEqual(self.status()["run"], before["claim"]["run"])
        self.execute.assert_called_once()

    def test_other_worker_claim(self):
        self.store.files["claims"] = {"run": "b" * 32}
        self.assertEqual(self.poll(), ("task", "already_claimed"))
        self.assertFalse((self.home / "active.json").exists())
        self.execute.assert_not_called()

    def test_external_result_without_claim_still_prevents_dispatch(self):
        self.store.files["results"] = {"state": "done"}
        self.assertIsNone(self.poll())
        with self.assertRaisesRegex(Problem, "claim_mismatch"):
            self.status()
        self.execute.assert_not_called()

    def test_interruption_does_not_replay(self):
        self.execute.side_effect = EOFError
        with self.assertRaises(EOFError):
            self.poll()
        self.assertEqual(self.local()["phase"], "running")
        self.assertEqual(self.poll(), ("task", "interrupted"))
        self.assertEqual(self.status()["state"], "interrupted")
        self.assertIsNone(self.poll())
        self.execute.assert_called_once()

    def pending(self):
        self.store.offline = "results"
        with self.assertRaisesRegex(Problem, "store_error"):
            self.poll()
        self.store.offline = None
        self.assertEqual(self.local()["phase"], "pending")
        self.assertNotIn("results", self.store.files)

    def test_pending_flush_does_not_open_page_or_repeat_turn(self):
        self.pending()
        preflight = Mock()
        self.assertEqual(self.poll(preflight), ("task", "done"))
        preflight.assert_not_called()
        self.execute.assert_called_once()
        self.assertEqual(self.status()["answer"], "Hello!")

    def test_result_ack_lost_after_write(self):
        self.store.lost_ack = "results"
        with self.assertRaisesRegex(Problem, "store_error"):
            self.poll()
        original = self.status()
        self.store.lost_ack = None
        self.assertEqual(self.poll(), ("task", "done"))
        self.assertEqual(self.status(), original)
        self.execute.assert_called_once()

    def test_conflicting_result_never_overwritten(self):
        self.pending()
        self.store.files["results"] = {"run": "another"}
        with self.assertRaisesRegex(Problem, "receipt_conflict"):
            self.poll()
        self.assertEqual(self.store.files["results"], {"run": "another"})
        self.assertEqual(self.local()["phase"], "pending")
        self.execute.assert_called_once()

    def test_changed_pending_job_or_claim_blocks_write(self):
        self.pending()
        self.store.sha = "b" * 64
        with self.assertRaisesRegex(Problem, "job_changed"):
            self.poll()
        self.store.sha = "a" * 64
        self.store.files["claims"]["run"] = "b" * 32
        with self.assertRaisesRegex(Problem, "claim_mismatch"):
            self.poll()
        self.assertNotIn("results", self.store.files)
        self.assertEqual(self.local()["phase"], "pending")
        self.execute.assert_called_once()

    def test_new_sha_while_ready_blocks_execution(self):
        self.store.offline = "claims"
        with self.assertRaisesRegex(Problem, "store_error"):
            self.poll()
        self.store.offline = None
        self.store.sha = "b" * 64
        with self.assertRaisesRegex(Problem, "job_changed"):
            self.poll()
        self.execute.assert_not_called()

    def test_reused_job_id_after_completion(self):
        self.poll()
        self.store.sha = "b" * 64
        self.assertIsNone(self.poll())
        with self.assertRaisesRegex(Problem, "claim_mismatch"):
            self.status()
        self.execute.assert_called_once()

    def test_mismatched_or_malformed_receipts(self):
        self.poll()
        original = deepcopy(self.store.files)
        for field, value in (("sha", "c" * 64), ("run", "c" * 32), ("started", -1),
                             ("finished", True), ("state", None), ("state", 42),
                             ("state", "running")):
            with self.subTest(field=field, value=value):
                self.store.files = deepcopy(original)
                self.store.files["results"][field] = value
                with self.assertRaisesRegex(Problem, "receipt_mismatch"):
                    self.status()
        for run in (42, "z" * 32, "a" * 31):
            with self.subTest(run=run):
                self.store.files = deepcopy(original)
                self.store.files["claims"]["run"] = self.store.files["results"]["run"] = run
                with self.assertRaisesRegex(Problem, "claim_mismatch"):
                    self.status()

    def test_missing_or_invalid_job(self):
        with self.assertRaisesRegex(Problem, "invalid_job_id"):
            receipt(self.store, "codex", "../task")
        self.store.files.clear()
        self.assertIsNone(self.poll())
        with self.assertRaisesRegex(Problem, "missing_job"):
            self.status()
        self.execute.assert_not_called()
