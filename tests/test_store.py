"""SQLite queue tests using only local temporary directories."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import Mock, patch

from tinyops.common import Problem
from tinyops.queue import Worker, receipt, single
from tinyops.store import LANES, Store


class SQLiteQueueTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.path = self.home / "data" / "queue.sqlite3"
        self.store = Store(self.path)
        self.execute = Mock(return_value={"state": "done", "answer": "OK"})

    def submit(self, key="task", lane="codex"):
        self.assertTrue(self.store.create(lane, "inbox", key, {"kind": "start", "prompt": key}))

    def poll(self):
        home = self.home / "codex"
        with single(home):
            return Worker(Store(self.path), "codex", home, self.execute).poll()

    def test_immutable_ids_and_lanes(self):
        for lane in LANES:
            self.submit(lane=lane)
            self.assertTrue(self.store.create(lane, "inbox", "task", {"prompt": "task", "kind": "start"}))
            self.assertFalse(self.store.create(lane, "inbox", "task", {"kind": "other"}))
            self.assertEqual(receipt(self.store, lane, "task"), {"state": "waiting"})
        self.assertEqual(self.poll(), ("task", "done"))
        for lane in ("claude-cli",):
            self.assertEqual(receipt(self.store, lane, "task"), {"state": "waiting"})
        result = receipt(self.store, "codex", "task")
        self.assertEqual(result["answer"], "OK")
        self.assertTrue(self.store.create("codex", "results", "task", result))
        self.assertFalse(self.store.create("codex", "results", "task", {"state": "timeout"}))

    def test_fifo_without_history_scan(self):
        for key in ("z", "a", "t"):
            self.submit(key)
        self.assertEqual(list(self.store.list_jobs("codex")), ["z", "a", "t"])
        with patch.object(Store, "list_jobs", side_effect=AssertionError):
            for key in ("z", "a", "t"):
                self.assertEqual(self.poll(), (key, "done"))
                self.assertEqual(receipt(self.store, "codex", key)["state"], "done")
            self.assertIsNone(self.poll())
        self.assertFalse((self.home / "codex" / "active.json").exists())

    def test_competing_workers_dispatch_only_once(self):
        self.submit()
        ready = Barrier(2)

        def compete(n):
            home = self.home / str(n)
            with single(home):
                worker = Worker(Store(self.path), "codex", home, self.execute)
                return worker.poll(lambda: ready.wait(timeout=10))

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(compete, range(2)))
        self.assertCountEqual(outcomes, [("task", "done"), ("task", "already_claimed")])
        self.execute.assert_called_once()
        self.assertIsNone(self.poll())

    def test_restart_after_dispatch(self):
        self.submit()
        self.execute.side_effect = EOFError
        with self.assertRaises(EOFError):
            self.poll()
        self.assertEqual(receipt(self.store, "codex", "task"), {"state": "claimed"})
        self.assertEqual(self.poll(), ("task", "interrupted"))
        self.assertIsNone(self.poll())
        self.execute.assert_called_once()

    def test_restart_after_lost_result_confirmation(self):
        self.submit()
        write = Store.create

        def lost_ack(store, lane, kind, key, obj):
            ok = write(store, lane, kind, key, obj)
            if kind == "results":
                raise Problem("store_error")
            return ok

        with patch.object(Store, "create", lost_ack), self.assertRaises(Problem):
            self.poll()
        self.assertEqual(self.poll(), ("task", "done"))
        self.assertIsNone(self.poll())
        self.execute.assert_called_once()

    def test_invalid_input_and_missing_records(self):
        self.submit()
        for lane, kind, key in (("other", "claims", "task"), ("codex", "invalid", "task"),
                                ("codex", "results", "bad/key")):
            with self.subTest(kind=kind), self.assertRaises(Problem):
                self.store.create(lane, kind, key, {})
        with self.assertRaisesRegex(Problem, "invalid_record"):
            self.store.create("codex", "inbox", "b", {"value": float("nan")})
        with self.assertRaisesRegex(Problem, "not_found"):
            self.store.read("codex", "claims", "task")
        with self.assertRaisesRegex(Problem, "job_changed"):
            self.store.read_job("codex", "task", "0" * 64)
