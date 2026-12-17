"""Read-only Codex CLI adapter. Run a single worker per queue directory."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import uuid

from .common import save, valid_prompt

ANSWER_LIMIT = 32_000


def _thread_id(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False


def valid(job: object) -> bool:
    """Accept only the four public envelopes. CLI options are always local."""
    if not isinstance(job, dict):
        return False
    kind = job.get("kind")
    if kind in ("list", "selftest"):
        return set(job) == {"kind"}
    if not valid_prompt(job.get("prompt")):
        return False
    if kind == "start":
        return set(job) == {"kind", "prompt"}
    return (
        kind == "resume"
        and set(job) == {"kind", "thread", "prompt"}
        and _thread_id(job["thread"])
    )


def _parse_turn(stdout: bytes, expected: str | None) -> dict:
    """Return only the final agent message from a complete, matching turn."""
    thread = None
    answer = None
    complete = False
    failed = {"state": "cli_failed"}
    for line in stdout.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            return failed
        if not isinstance(event, dict):
            return failed
        kind = event.get("type")
        if kind == "thread.started":
            current = event.get("thread_id")
            if thread or not _thread_id(current) or (expected and current != expected):
                return {"state": "id_mismatch"}
            thread = current
        elif kind == "item.completed":
            item = event.get("item")
            if not thread or complete or not isinstance(item, dict):
                return failed
            if item.get("type") == "agent_message":
                answer = item.get("text")
        elif kind == "turn.completed":
            if complete or not thread:
                return failed
            complete = True
        elif kind in ("turn.failed", "error"):
            return failed

    if not complete or not isinstance(answer, str) or not answer.strip():
        return failed
    # Escaped lone surrogates parse as JSON, but cannot form a UTF-8 receipt.
    try:
        answer.encode("utf-8")
    except UnicodeEncodeError:
        return failed
    return {
        "state": "done",
        "thread": thread,
        "answer": answer[:ANSWER_LIMIT],
        "truncated": len(answer) > ANSWER_LIMIT,
    }


class Codex:
    """Scope approved thread IDs to this local queue, never to a remote registry."""

    def __init__(self, home: Path):
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.registry = home / "threads.json"

    def allowed(self) -> list[str]:
        try:
            raw = self.registry.read_bytes()
        except FileNotFoundError:
            return []
        threads = json.loads(raw)
        if not isinstance(threads, list) or not all(map(_thread_id, threads)):
            raise ValueError("Invalid local thread registry")
        return threads

    def register(self, thread: str) -> None:
        """Approve a new thread or explicitly enroll an existing one locally."""
        if not _thread_id(thread):
            raise ValueError("Expected a full lowercase UUID")
        save(self.registry, sorted(set(self.allowed()) | {thread}))

    def execute(self, job: dict) -> dict:
        if not valid(job):
            return {"state": "invalid"}
        try:
            if job["kind"] == "list":
                return {"state": "done", "threads": self.allowed()}
            if job["kind"] == "selftest":
                return self._selftest()
            return self._turn(job["prompt"], job.get("thread"))
        except (OSError, ValueError, RecursionError):
            # Do not send paths, raw CLI output or configuration details upstream.
            return {"state": "local_error"}

    def _turn(self, prompt: str, thread: str | None = None) -> dict:
        if thread and thread not in self.allowed():
            return {"state": "not_approved"}
        executable = shutil.which("codex")
        if not executable:
            return {"state": "cli_missing"}
        command = [
            executable, "exec", "--json", "--ignore-user-config", "--ignore-rules",
            "--skip-git-repo-check", "--sandbox", "read-only",
            "--disable", "shell_tool", "--disable", "multi_agent",
        ]
        if thread:
            command.extend(["resume", thread])
        command.append("-")
        # Run with local CLI login and OS settings only. Keep credentials from
        # unrelated applications, including the tunnel, out of the child.
        allowed = {
            "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR",
            "PATH", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
            "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "USERPROFILE",
            "HOMEDRIVE", "HOMEPATH", "USERNAME", "USERDOMAIN", "APPDATA",
            "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
            "PROGRAMW6432", "TEMP", "TMP", "OS", "PATHEXT", "PROCESSOR_ARCHITECTURE",
            "NUMBER_OF_PROCESSORS", "CODEX_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME",
        }
        env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
        # Never inherit the checkout as the CLI's working directory. Prompts go
        # through stdin so they cannot become flags or appear in process listings.
        with tempfile.TemporaryDirectory(prefix="tinyops-") as work:
            try:
                proc = subprocess.run(
                    command, cwd=work, env=env, input=prompt.encode("utf-8"),
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=900,
                )
            except subprocess.TimeoutExpired:
                return {"state": "timeout"}
        if proc.returncode:
            return {"state": "cli_failed", "exit": proc.returncode}
        result = _parse_turn(proc.stdout, thread)
        if result["state"] == "done" and not thread:
            self.register(result["thread"])
        return result

    def _selftest(self) -> dict:
        code = uuid.uuid4().hex[:14]
        first = self._turn(f"Remember this code for the next turn: {code}. Reply only OK.")
        if first["state"] != "done":
            return first
        second = self._turn("Repeat only the previous code.", first["thread"])
        if second["state"] != "done":
            return second
        matched = second["answer"].strip() == code
        return {
            "state": "pass" if matched else "mismatch",
            "thread": first["thread"],
            "resumed": second["thread"],
            "first_ok": first["answer"].strip() == "OK",
            "matched": matched,
        }
