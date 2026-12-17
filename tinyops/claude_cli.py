"""Local Claude Code sessions with fixed options and no imported session IDs."""

import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import uuid

from .common import save, valid_prompt

ANSWER_LIMIT = 32_000
_SUBSCRIPTIONS = ("pro", "max", "team", "enterprise")
_LOGIN_ENV = {
    "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR",
    "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
    "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "USERPROFILE",
    "HOMEDRIVE", "HOMEPATH", "USERNAME", "USERDOMAIN", "APPDATA",
    "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
    "PROGRAMW6432", "TEMP", "TMP", "OS", "PATHEXT", "PROCESSOR_ARCHITECTURE",
    "NUMBER_OF_PROCESSORS", "CLAUDE_CONFIG_DIR",
}


def _session_id(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = uuid.UUID(value)
        return parsed.int != 0 and str(parsed) == value
    except ValueError:
        return False


def valid(job: object) -> bool:
    if not isinstance(job, dict):
        return False
    kind = job.get("kind")
    if kind in ("list", "selftest"):
        return set(job) == {"kind"}
    prompt = job.get("prompt")
    if not valid_prompt(prompt) or re.match(r"^[\s\ufeff\u200b]*[/!]", prompt):
        return False
    if kind == "start":
        return set(job) == {"kind", "prompt"}
    return (
        kind == "resume"
        and set(job) == {"kind", "session", "prompt"}
        and _session_id(job["session"])
    )


def _environment() -> dict:
    # The CLI must use the local login. In particular, do not forward provider
    # credentials, proxy endpoints, runtime injection flags or tunnel credentials.
    env = {k: v for k, v in os.environ.items() if k in _LOGIN_ENV}
    if os.name == "nt":
        root = Path(env.get("SYSTEMROOT", ""))
        if not root.is_absolute() or not env.get("USERPROFILE"):
            raise ValueError("Missing Windows login environment")
        env["PATH"] = os.pathsep.join((str(root / "System32"), str(root)))
    else:
        env["PATH"] = os.defpath
    env.update(
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
        DISABLE_AUTOUPDATER="1",
        CLAUDE_CODE_USE_BEDROCK="0",
        CLAUDE_CODE_USE_VERTEX="0",
        CLAUDE_CODE_USE_FOUNDRY="0",
    )
    return env


def _unique_object(pairs: list) -> dict:
    obj = dict(pairs)
    if len(pairs) != len(obj):
        raise ValueError("Duplicate field")
    return obj


def _reject_constant(_: str):
    raise ValueError("Invalid JSON number")


def _response(raw: bytes) -> dict:
    if not raw or len(raw) > 16_777_216:
        return {}
    try:
        obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                         parse_constant=_reject_constant)
    except (ValueError, RecursionError, OverflowError):
        return {}
    return obj if isinstance(obj, dict) else {}


def _verified(exe: str, options: dict) -> bool:
    try:
        check = subprocess.run(
            [exe, "auth", "status"], stdin=subprocess.DEVNULL, timeout=20, **options
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    auth = _response(check.stdout)
    return (
        check.returncode == 0
        and auth.get("loggedIn") is True
        and auth.get("authMethod") == "claude.ai"
        and auth.get("apiProvider") == "firstParty"
        and auth.get("subscriptionType") in _SUBSCRIPTIONS
    )


class ClaudeCLI:
    """One private mailbox and one stable working directory per CLI lane."""

    def __init__(self, home: Path):
        self.work = home / "work"
        self.work.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.registry = home / "sessions.json"

    def allowed(self) -> list[str]:
        try:
            raw = self.registry.read_bytes()
        except FileNotFoundError:
            return []
        sessions = json.loads(raw)
        if not isinstance(sessions, list) or not all(map(_session_id, sessions)):
            raise ValueError("Invalid local session registry")
        return sessions

    def execute(self, job: dict) -> dict:
        if not valid(job):
            return {"state": "invalid"}
        try:
            if job["kind"] == "list":
                return {"state": "done", "sessions": self.allowed()}
            if job["kind"] == "selftest":
                return self._selftest()
            return self._turn(job["prompt"], job.get("session"))
        except (OSError, ValueError, RecursionError, OverflowError):
            return {"state": "local_error"}

    def _turn(self, prompt: str, previous: str | None = None) -> dict:
        sessions = self.allowed()
        if previous and previous not in sessions:
            return {"state": "not_approved"}
        session = previous or str(uuid.uuid4())
        name = "claude.exe" if os.name == "nt" else "claude"
        exe = shutil.which(name)
        if not exe or not Path(exe).is_absolute() or Path(exe).name.lower() != name:
            return {"state": "cli_missing"}
        options = dict(
            cwd=self.work, env=_environment(), shell=False,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        # Check login before every invocation, including the second self-test turn.
        if not _verified(exe, options):
            return {"state": "auth_unverified"}
        command = [
            exe, "--safe-mode", "--restricted", "--strict-mcp-config",
            "--tools", "", "--disable-slash-commands", "--disallowedTools", "mcp__*",
            "--permission-mode", "dontAsk", "-p", "--output-format", "json",
            "--resume" if previous else "--session-id", session,
        ]
        try:
            proc = subprocess.run(command, input=prompt.encode("utf-8"), timeout=900, **options)
        except subprocess.TimeoutExpired:
            return {"state": "timeout"}
        if proc.returncode:
            return {"state": "cli_failed"}
        result = _response(proc.stdout)
        if result.get("type") != "result":
            return {"state": "invalid_response"}
        if result.get("session_id") != session:
            return {"state": "session_mismatch"}
        if result.get("subtype") != "success" or result.get("is_error") is not False:
            return {"state": "cli_failed"}
        answer = result.get("result")
        if not isinstance(answer, str) or not answer.strip() or re.search(r"[\ud800-\udfff]", answer):
            return {"state": "invalid_response"}
        # Enroll only a locally allocated ID confirmed by a successful CLI result.
        if previous is None:
            save(self.registry, sorted(set(sessions) | {session}))
        return {
            "state": "done",
            "session": session,
            "answer": answer[:ANSWER_LIMIT],
            "truncated": len(answer) > ANSWER_LIMIT,
        }

    def _selftest(self) -> dict:
        code = secrets.token_hex(7)
        first = self._turn(f"Remember this code for the next turn: {code}. Reply only OK.")
        if first["state"] != "done":
            return first
        second = self._turn("Repeat only the previous code.", first["session"])
        if second["state"] != "done":
            return second
        matched = second["answer"].strip() == code
        return {
            "state": "pass" if matched else "mismatch",
            "session": first["session"],
            "resumed": second["session"],
            "first_ok": first["answer"].strip() == "OK",
            "matched": matched,
        }
