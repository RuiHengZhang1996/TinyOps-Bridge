"""Offline CLI contract tests. Every subprocess invocation is intercepted."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import uuid

from tinyops.codex import Codex, valid


def reply(thread, text="reply"):
    events = [
        {"type": "thread.started", "thread_id": thread},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "draft"}},
        {"type": "item.completed", "item": {"type": "agent_message", "text": text}},
        {"type": "turn.completed"},
    ]
    return subprocess.CompletedProcess([], 0, b"\n".join(json.dumps(e).encode() for e in events))


class CodexTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.adapter = Codex(self.home)
        self.thread = str(uuid.uuid4())
        self.start = {"kind": "start", "prompt": "--example 你好"}
        self.resume = {"kind": "resume", "thread": self.thread, "prompt": "next"}
        which = patch("tinyops.codex.shutil.which", return_value="codex")
        run = patch("tinyops.codex.subprocess.run", return_value=reply(self.thread))
        self.which = which.start()
        self.addCleanup(which.stop)
        self.run = run.start()
        self.addCleanup(run.stop)

    def test_reject_unknown_fields_and_invalid_values(self):
        for job in (
            None, [], {}, {"kind": []}, {"kind": "allow", "thread": self.thread},
            {"kind": "list", "prompt": "extra"}, {"kind": "selftest", "args": []},
            {**self.start, "cwd": "other"}, {**self.start, "prompt": "  "},
            {**self.start, "prompt": "x\0y"}, {**self.start, "prompt": "z" * 12001},
            {**self.resume, "thread": "--last"}, {**self.resume, "thread": None},
        ):
            with self.subTest(job=job):
                self.assertFalse(valid(job))
                self.assertEqual(self.adapter.execute(job), {"state": "invalid"})
        self.run.assert_not_called()

    def test_registry_persists_and_is_scoped(self):
        self.assertEqual(self.adapter.execute(self.resume)["state"], "not_approved")
        self.run.assert_not_called()
        self.assertEqual(self.adapter.execute(self.start)["answer"], "reply")
        reopened = Codex(self.home)
        self.assertEqual(reopened.execute({"kind": "list"})["threads"], [self.thread])
        self.assertEqual(reopened.execute(self.resume)["state"], "done")
        self.assertEqual(self.run.call_args.args[0][-3:], ["resume", self.thread, "-"])
        self.assertEqual(Codex(self.home / "other").allowed(), [])

    def test_local_approval_and_corrupt_registry(self):
        with self.assertRaises(ValueError):
            self.adapter.register("--last")
        self.adapter.register(self.thread)
        self.adapter.register(self.thread)
        self.assertEqual(self.adapter.allowed(), [self.thread])
        self.adapter.registry.write_text(json.dumps({self.thread: True}), encoding="utf-8")
        self.assertEqual(self.adapter.execute(self.resume)["state"], "local_error")
        self.run.assert_not_called()

    def test_read_only_flags_and_stdin(self):
        with patch.dict(os.environ, {"CONTROL_PLANE_TEST_SETTING": "test", "TUNNEL_TEST_SETTING": "test"}):
            self.adapter.execute(self.start)
        args = self.run.call_args.args[0]
        options = self.run.call_args.kwargs
        self.assertEqual(args[args.index("--sandbox") + 1], "read-only")
        disabled = [args[i + 1] for i, arg in enumerate(args) if arg == "--disable"]
        self.assertEqual(disabled, ["shell_tool", "multi_agent"])
        self.assertIn("--ignore-user-config", args)
        self.assertIn("--ignore-rules", args)
        self.assertFalse(options.get("shell"))
        self.assertFalse(any(k.upper().startswith(("CONTROL_PLANE_", "TUNNEL_")) for k in options["env"]))
        self.assertEqual(options["input"].decode(), self.start["prompt"])
        self.assertNotIn(self.start["prompt"], args)
        self.assertEqual(args[-1], "-")
        self.assertFalse(Path(options["cwd"]).exists())

    def test_no_reply_from_wrong_thread(self):
        self.adapter.register(self.thread)
        self.run.return_value = reply(str(uuid.uuid4()), "unexpected")
        self.assertEqual(self.adapter.execute(self.resume), {"state": "id_mismatch"})
        self.assertEqual(self.adapter.allowed(), [self.thread])

    def test_incomplete_or_unparseable_turn_never_enrolled(self):
        incomplete = reply(self.thread).stdout.rsplit(b"\n", 1)[0]
        for raw in (incomplete, b"[]", b"broken", reply(self.thread, None).stdout,
                    reply(self.thread, "\ud800").stdout,
                    incomplete + b'\n{"type":"turn.failed"}'):
            self.run.return_value = subprocess.CompletedProcess([], 0, raw)
            self.assertEqual(self.adapter.execute(self.start), {"state": "cli_failed"})
        self.assertEqual(self.adapter.allowed(), [])

    def test_local_errors_do_not_leak_metadata(self):
        self.which.return_value = None
        self.assertEqual(self.adapter.execute(self.start), {"state": "cli_missing"})
        self.run.assert_not_called()
        self.which.return_value = "codex"
        self.run.return_value = subprocess.CompletedProcess([], 1, b"output", b"diagnostics")
        self.assertEqual(self.adapter.execute(self.start), {"state": "cli_failed", "exit": 1})
        self.run.side_effect = subprocess.TimeoutExpired(["codex"], 900)
        self.assertEqual(self.adapter.execute(self.start), {"state": "timeout"})
        self.run.side_effect = OSError("private path")
        self.assertEqual(self.adapter.execute(self.start), {"state": "local_error"})
        self.assertEqual(self.adapter.allowed(), [])

    def test_truncation(self):
        self.run.return_value = reply(self.thread, "a" * 32001)
        result = self.adapter.execute(self.start)
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["answer"]), 32000)

    def test_selftest_resumes_same_thread(self):
        challenge = uuid.uuid4()
        for text, expected in ((challenge.hex[:14], "pass"), ("wrong", "mismatch")):
            self.run.side_effect = [reply(self.thread, "OK"), reply(self.thread, text)]
            with patch("tinyops.codex.uuid.uuid4", return_value=challenge):
                result = self.adapter.execute({"kind": "selftest"})
            self.assertEqual(result["state"], expected)
            self.assertEqual(result["resumed"], self.thread)
            self.assertNotIn("answer", result)
            self.assertEqual(self.run.call_args.args[0][-3:], ["resume", self.thread, "-"])
