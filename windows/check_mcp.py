"""Check the local MCP server and two running workers using list requests only."""

import asyncio
from contextlib import redirect_stderr, redirect_stdout
from datetime import timedelta
from importlib.metadata import version
import json
import os
from pathlib import Path
import re
import sys


async def call(session, name, args):
    reply = await session.call_tool(name, args)
    if reply.isError or not isinstance(reply.structuredContent, dict):
        raise ValueError
    return reply.structuredContent


async def probe(session, lane, results):
    info = await call(session, "tinyops_status", {})
    if info.get("version") != '0.3.0-cli-preview' or lane not in info.get("cli_lanes", []):
        return
    key = info.get("request_id")
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
        return
    pair = {"lane": lane, "request_id": key}
    sent = await call(session, "tinyops_submit", {**pair, "kind": "list"})
    if sent.get("accepted") is not True or any(sent.get(k) != v for k, v in pair.items()):
        return
    # Inspect only routing metadata and the terminal state. No session data is logged.
    receipt = await call(session, "tinyops_result", {**pair, "wait_seconds": 12})
    field = "threads" if lane == "codex" else "sessions"
    if (receipt.get("state") == "done" and isinstance(receipt.get(field), list)
            and all(receipt.get(k) == v for k, v in pair.items())):
        results[lane] = "pass"


async def verify(entry, results, quiet):
    if not entry.is_absolute() or not entry.is_file() or entry.name.lower() != "bridge.py":
        return
    if version("mcp") != "1.29.0":
        return
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=sys.executable, args=["-I", "-B", str(entry), "mcp"], cwd=entry.parent,
        env={k: os.environ[k] for k in ("HOME", "USERPROFILE", "SystemRoot", "TEMP", "TMP")
             if k in os.environ},
    )
    async with stdio_client(params, errlog=quiet) as (reader, writer):
        async with ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=18)) as session:
            server = (await session.initialize()).serverInfo
            if server.name != "tinyops-bridge" or server.version != '0.3.0-cli-preview':
                return
            names = {tool.name for tool in (await session.list_tools()).tools}
            if not {"tinyops_status", "tinyops_submit", "tinyops_result"} <= names:
                return
            await asyncio.gather(*(probe(session, lane, results) for lane in results),
                                 return_exceptions=True)


def main():
    results = {"codex": "fail", "claude-cli": "fail"}
    # Keep SDK diagnostics, subprocess errors and local paths out of installer logs.
    with open(os.devnull, "w") as quiet, redirect_stdout(quiet), redirect_stderr(quiet):
        try:
            if len(sys.argv) == 2:
                task = verify(Path(sys.argv[1]), results, quiet)
                asyncio.run(asyncio.wait_for(task, timeout=30))
        except (Exception, KeyboardInterrupt):
            pass
    print(json.dumps(results, separators=(",", ":")), flush=True)
    return 0 if all(value == "pass" for value in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
