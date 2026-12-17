"""MCP tests use a temporary home. No model credentials, network or browser."""
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import uuid

from tinyops.cli import configure, load_config
from tinyops.common import Problem
from tinyops.mcp_server import dispatch
from tinyops.queue import Worker, single


ENTRY = str(Path(__file__).resolve().parents[1] / "bridge.py")


class Requests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "test"
        configure(self.root)
        self.target = {"lane": "claude-cli", "request_id": uuid.uuid4().hex}

    def send(self, **extra):
        return dispatch(self.root, "tinyops_submit", {**self.target, **extra})

    async def test_no_credentials_paths_or_settings(self):
        info = await dispatch(self.root, "tinyops_status", {})
        self.assertEqual(info["cli_lanes"], ["codex", "claude-cli"])
        self.assertNotIn("web_configured", info)
        self.assertNotIn(str(self.root), json.dumps(info))
        for args in ({"kind": "start", "prompt": "hello", "cwd": "work"},
                     {"kind": "main", "lane": "claude", "prompt": "hi"},
                     {"kind": "main", "lane": "claude", "url": "other", "prompt": "hi"},
                     {"kind": "resume", "thread": str(uuid.uuid4()), "prompt": "hi"},
                     {"kind": "list", "request_id": "bad"},
                     {"kind": "start", "prompt": "/run"},
                     {"kind": "start", "prompt": "!run"},
                     {"kind": "allow"}, {"kind": "unknown"}, {"kind": "list", "lane": "other"}):
            with self.subTest(args=args), self.assertRaises(Problem):
                await self.send(**args)
        for name in ("tinyops_install", "tinyops_setup", "run", "native"):
            with self.assertRaises(Problem):
                await dispatch(self.root, name, {})
        store, _ = load_config(self.root)
        self.assertFalse(any(store.list_jobs(lane) for lane in ("codex", "claude-cli")))

    async def test_retries_and_no_cross_lane(self):
        a = await self.send(kind="list")
        self.assertTrue(a["accepted"])
        self.assertEqual(a, await self.send(kind="list"))
        with self.assertRaisesRegex(Problem, "id_conflict"):
            await self.send(kind="start", prompt="different")
        with self.assertRaisesRegex(Problem, "missing_job"):
            await dispatch(self.root, "tinyops_result", {**self.target, "lane": "codex"})
        with self.assertRaisesRegex(Problem, "invalid_wait"):
            await dispatch(self.root, "tinyops_result", {**self.target, "wait_seconds": 21})

    async def test_both_lists_no_model_and_schema_is_cli_only(self):
        from tinyops.mcp_server import KINDS, LANE
        self.assertEqual(LANE["enum"], ["codex", "claude-cli"])
        self.assertNotIn("main", KINDS)
        store, folder = load_config(self.root)
        for lane, field in (("codex", "threads"), ("claude-cli", "sessions")):
            target = {"lane": lane, "request_id": uuid.uuid4().hex}
            await dispatch(self.root, "tinyops_submit", {**target, "kind": "list"})
            def local_list(job):
                self.assertEqual(job, {"kind": "list"})
                return {"state": "done", field: []}
            with single(folder / lane):
                Worker(store, lane, folder / lane, local_list).poll()
            out = await dispatch(self.root, "tinyops_result", target)
            self.assertEqual(out["state"], "done")
            self.assertEqual(out[field], [])


@unittest.skipUnless(importlib.util.find_spec("mcp"), "optional MCP SDK not installed")
class StdioRoundTrip(unittest.IsolatedAsyncioTestCase):
    async def test_discover_submit_worker_receipt(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        with tempfile.TemporaryDirectory() as home:
            env = {"HOME": home, "USERPROFILE": home, "PYTHONDONTWRITEBYTECODE": "1"}
            env.update({k: os.environ[k] for k in ("SystemRoot", "WINDIR", "TEMP", "TMP", "PATH")
                        if k in os.environ})
            def invoke(*args):
                return subprocess.run([sys.executable, "-I", "-B", ENTRY, *args], env=env,
                                      cwd=home, capture_output=True, check=True, timeout=15)
            invoke("init")
            params = StdioServerParameters(command=sys.executable, args=["-I", "-B", ENTRY, "mcp"],
                                           env=env, cwd=home)
            async with stdio_client(params) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    tools = (await session.list_tools()).tools
                    self.assertEqual({t.name for t in tools},
                                     {"tinyops_status", "tinyops_submit", "tinyops_result"})
                    info = (await session.call_tool("tinyops_status", {})).structuredContent
                    self.assertEqual(info["version"], '0.3.0-cli-preview')
                    for lane, field in [("codex", "threads"), ("claude-cli", "sessions")]:
                        pair = {"lane": lane, "request_id": info["request_id"]}
                        args = {**pair, "kind": "list"}
                        self.assertTrue((await session.call_tool("tinyops_submit",
                                                               {**args, "args": []})).isError)
                        sent = await session.call_tool("tinyops_submit", args)
                        self.assertTrue(sent.structuredContent["accepted"])
                        before = await session.call_tool("tinyops_result", pair)
                        self.assertEqual(before.structuredContent["state"], "waiting")
                        await asyncio.to_thread(invoke, "run", "--once", "--lane", lane)
                        done = await session.call_tool("tinyops_result", pair)
                        self.assertEqual(done.structuredContent["state"], "done")
                        self.assertEqual(done.structuredContent[field], [])
                        self.assertNotIn("sha", done.structuredContent)
                        self.assertFalse((await session.call_tool("tinyops_submit", args)).isError)
                        proc = await asyncio.to_thread(invoke, "run", "--once", "--lane", lane)
                        self.assertIn(b"No new jobs", proc.stdout)
