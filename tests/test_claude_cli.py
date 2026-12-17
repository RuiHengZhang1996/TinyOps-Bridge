"""Offline Claude Code tests. Both auth status and prompt calls are mocked."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import uuid

from tinyops.claude_cli import ClaudeCLI, valid


def process(obj, code=0):
    raw = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
    return subprocess.CompletedProcess([], code, raw, b"local diagnostics")


class ClaudeCLITests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.adapter = ClaudeCLI(self.home)
        self.start = {"kind": "start", "prompt": "Hello 你好"}
        self.login = dict(loggedIn=True, authMethod="claude.ai",
                          apiProvider="firstParty", subscriptionType="pro")
        self.auth = process(self.login)
        self.turns = []
        self.answers = ["reply"]
        self.fields = {}
        self.exe = self.home / ("claude.exe" if os.name == "nt" else "claude")
        which = patch("tinyops.claude_cli.shutil.which", return_value=str(self.exe))
        run = patch("tinyops.claude_cli.subprocess.run", side_effect=self.simulate)
        self.which = which.start()
        self.addCleanup(which.stop)
        self.run = run.start()
        self.addCleanup(run.stop)

    def simulate(self, command, **options):
        self.assertFalse(options["shell"])
        self.assertEqual(options["stderr"], subprocess.DEVNULL)
        if command[1:] == ["auth", "status"]:
            self.assertEqual(options["stdin"], subprocess.DEVNULL)
            self.assertNotIn("input", options)
            return self.auth
        self.turns.append(command)
        reply = dict(type="result", subtype="success", is_error=False,
                     session_id=command[-1], result=self.answers[-1])
        if len(self.answers) > 1:
            self.answers.pop(0)
        return process({**reply, **self.fields})

    def test_fixed_flags_utf8_and_login_environment(self):
        excluded = {"CONTROL_PLANE_TEST", "TUNNEL_TEST", "ANTHROPIC_BASE_URL",
                    "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "NODE_OPTIONS"}
        with patch.dict(os.environ, dict.fromkeys(excluded, "test")):
            result = self.adapter.execute(self.start)
        self.assertEqual(result["state"], "done")
        self.assertEqual(self.run.call_count, 2)
        for call in self.run.call_args_list:
            self.assertTrue(excluded.isdisjoint(call.kwargs["env"]))
            self.assertEqual(call.kwargs["cwd"], self.home / "work")
        self.assertEqual(self.run.call_args.kwargs["input"].decode(), self.start["prompt"])
        self.assertEqual(self.turns[0][1:], [
            "--safe-mode", "--restricted", "--strict-mcp-config", "--tools", "",
            "--disable-slash-commands", "--disallowedTools", "mcp__*",
            "--permission-mode", "dontAsk", "-p", "--output-format", "json",
            "--session-id", result["session"],
        ])

    def test_resume_only_locally_created_sessions(self):
        session = self.adapter.execute(self.start)["session"]
        reopened = ClaudeCLI(self.home)
        self.assertEqual(reopened.execute({"kind": "list"})["sessions"], [session])
        job = {"kind": "resume", "session": session, "prompt": "go"}
        self.assertEqual(reopened.execute(job)["state"], "done")
        self.assertEqual(self.turns[-1][-2:], ["--resume", session])
        self.assertEqual(ClaudeCLI(self.home / "other").execute(job)["state"], "not_approved")
        self.assertEqual(self.run.call_count, 4)

    def test_reject_extra_fields_commands_and_noncanonical_ids(self):
        for job in (None, [], {"kind": "list", "args": []}, {"kind": "allow"},
                    {**self.start, "cwd": "other"}, {**self.start, "session": str(uuid.uuid4())},
                    {**self.start, "url": "example"}, {"kind": "resume", "prompt": "go"}):
            self.assertFalse(valid(job))
        for text in ("", " \n /cmd", "!cmd", "\ufeff\u200b !cmd", "\0", "x" * 12001):
            self.assertEqual(self.adapter.execute({**self.start, "prompt": text})["state"], "invalid")
        for session in ("--last", "../test", "chan_demo", str(uuid.UUID(int=0)), None):
            job = {"kind": "resume", "session": session, "prompt": "go"}
            self.assertEqual(self.adapter.execute(job)["state"], "invalid")
        self.run.assert_not_called()

    def test_requires_verified_subscription(self):
        for bad in (dict(authMethod="api_key"), dict(apiProvider="thirdParty"),
                    dict(subscriptionType="unknown"), dict(loggedIn=1), dict(loggedIn=False)):
            self.auth = process({**self.login, **bad})
            self.assertEqual(self.adapter.execute(self.start), {"state": "auth_unverified"})
        for bad in (process(b"bad"), process(self.login, 1), process({"loggedIn": True}),
                    process(json.dumps(self.login).encode()[:-1] + b',"loggedIn":true}')):
            self.auth = bad
            self.assertEqual(self.adapter.execute(self.start), {"state": "auth_unverified"})
        self.run.side_effect = subprocess.TimeoutExpired("auth", 20)
        self.assertEqual(self.adapter.execute(self.start), {"state": "auth_unverified"})
        self.assertFalse(self.turns)
        self.assertFalse(self.adapter.allowed())

    def test_invalid_results_are_never_registered_or_forwarded(self):
        for fields, expected in (
            (dict(session_id=str(uuid.uuid4())), "session_mismatch"),
            (dict(subtype="error"), "cli_failed"), (dict(is_error=0), "cli_failed"),
            (dict(type="message"), "invalid_response"), (dict(result={}), "invalid_response"),
            (dict(result=" "), "invalid_response"), (dict(result="\udfff"), "invalid_response"),
        ):
            self.fields = fields
            self.assertEqual(self.adapter.execute(self.start), {"state": expected})
        self.assertEqual(self.adapter.allowed(), [])

    def test_process_failures(self):
        for failed, state in (
            (process(b"broken"), "invalid_response"), (process(b"details", 1), "cli_failed"),
            (subprocess.TimeoutExpired("cli", 900), "timeout"), (OSError("path"), "local_error"),
        ):
            self.run.side_effect = [self.auth, failed]
            self.assertEqual(self.adapter.execute(self.start), {"state": state})
        self.which.return_value = str(self.home / "claude.cmd")
        self.assertEqual(self.adapter.execute(self.start), {"state": "cli_missing"})
        self.assertFalse(self.adapter.allowed())

    def test_truncation(self):
        self.answers = ["a" * 32001]
        result = self.adapter.execute(self.start)
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["answer"]), 32000)

    def test_selftest_rechecks_auth_and_resumes(self):
        for answer, state in (("code", "pass"), ("other", "mismatch")):
            self.answers = ["OK", answer]
            with patch("tinyops.claude_cli.secrets.token_hex", return_value="code"):
                result = self.adapter.execute({"kind": "selftest"})
            self.assertEqual(result["state"], state)
            self.assertEqual(result["session"], result["resumed"])
            self.assertEqual(self.turns[-1][-2:], ["--resume", result["session"]])
            self.assertNotIn("answer", result)
        self.assertEqual(self.run.call_count, 8)
