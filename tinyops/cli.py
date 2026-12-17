"""Local configuration and operator commands. No background services by default."""
import argparse
import json
from pathlib import Path
import sys
import time
import uuid

from . import codex
from .common import Problem, save, valid_key
from .store import CLI_LANES, LANES, Store
from .queue import Worker, receipt, single

ROOT = Path.home() / ".tinyops-bridge-cli-preview"


def configure(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = root / "config.json"
    if path.exists():
        load_config(root)
        return
    Store(root / "queue.sqlite3")
    save(path, {"format": "cli-preview-1"})


def load_config(root):
    path = root / "config.json"
    if not path.is_file():
        raise Problem("run_init_first")
    try:
        config = json.loads(path.read_bytes())
    except (ValueError, RecursionError):
        raise Problem("invalid_config") from None
    if config != {"format": "cli-preview-1"}:
        raise Problem("invalid_config")
    return Store(root / "queue.sqlite3"), root / "state"


def parse(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    cmd = parser.add_subparsers(dest="command", required=True)
    cmd.add_parser("demo", help="try a synthetic local round trip without credentials")
    cmd.add_parser("init", help="initialize the local CLI queue")
    cmd.add_parser("mcp", help="serve the local queue over MCP stdio")
    run = cmd.add_parser("run", help="process one local CLI inbox in the foreground")
    run.add_argument("--lane", choices=CLI_LANES, default="codex", help="default is codex")
    run.add_argument("--once", action="store_true", help="process at most one task or recovery")
    submit = cmd.add_parser("submit", help="create a job, reading prompt text from stdin")
    submit.add_argument("kind", choices=["start", "resume", "list", "selftest"])
    submit.add_argument("--lane", choices=LANES, help="default is codex")
    submit.add_argument("--thread", help="registered Codex thread UUID for resume")
    submit.add_argument("--session", help="registered Claude Code CLI session UUID for resume")
    status = cmd.add_parser("result", help="verify claim and result against current inbox")
    status.add_argument("lane", choices=LANES)
    status.add_argument("key")
    cmd.add_parser("allow", help="approve an existing Codex conversation locally").add_argument("thread")
    return parser.parse_args(argv)


def _check_options(lane, kind, thread, session):
    if lane not in LANES:
        raise Problem("invalid_lane")
    if kind not in ("start", "resume", "list", "selftest"):
        raise Problem("invalid_kind")
    if (kind == "resume" and lane == "codex") != (thread is not None):
        raise Problem("invalid_thread_option")
    if (kind == "resume" and lane == "claude-cli") != (session is not None):
        raise Problem("invalid_session_option")


def enqueue(store, lane, key, kind, prompt=None, thread=None, session=None):
    """Validate a local CLI or MCP request before creating its immutable job."""
    _check_options(lane, kind, thread, session)
    if not valid_key(key):
        raise Problem("invalid_job_id")
    job = {"kind": kind}
    if prompt is not None:
        job["prompt"] = prompt
    if thread is not None:
        job["thread"] = thread
    if session is not None:
        job["session"] = session
    if lane == "claude-cli":
        from . import claude_cli
        valid = claude_cli.valid(job)
    else:
        valid = codex.valid(job)
    if not valid:
        raise Problem("invalid_job")
    if not store.create(lane, "inbox", key, job):
        raise Problem("id_conflict")


def submit(store, kind, thread=None, *, lane=None, session=None):
    if lane is None:
        lane = "codex"
    # Reject inconsistent options before waiting on an interactive input pipe.
    _check_options(lane, kind, thread, session)
    prompt = None
    if kind in ("start", "resume"):
        text = sys.stdin.read(12003)
        if len(text) > 12002:
            raise Problem("invalid_job")
        prompt = text.removesuffix("\n").removesuffix("\r")
    key = uuid.uuid4().hex
    enqueue(store, lane, key, kind, prompt, thread, session)
    print("Queued.")
    print(f"Check with: python bridge.py result {lane} {key}", flush=True)


def run_cli(store, lane, home, once):
    if lane not in CLI_LANES:
        raise Problem("invalid_lane")
    with single(home):
        if lane == "claude-cli":
            from .claude_cli import ClaudeCLI
            adapter = ClaudeCLI(home)
            label = "Claude Code CLI"
        else:
            adapter = codex.Codex(home)
            label = "Codex"
        worker = Worker(store, lane, home, adapter.execute)
        print(f"{label} inbox active. Stop with Ctrl+C between jobs.", flush=True)
        while True:
            outcome = worker.poll()
            if outcome:
                print(*outcome, flush=True)
            elif once:
                print("No new jobs.")
            if once:
                break
            time.sleep(1)


def command(args, root):
    action = args.command
    if action == "demo":
        from .demo import demo
        return demo()
    if action == "mcp":
        from .mcp_server import serve
        return serve(root)
    if action == "init":
        configure(root)
        print("Local queue configured. No workers started.")
        return
    store, folder = load_config(root)
    if action == "run":
        run_cli(store, args.lane, folder / args.lane, args.once)
    elif action == "allow":
        with single(folder / "codex"):
            codex.Codex(folder / "codex").register(args.thread)
        print("Approved for this queue. Local clients can now resume this thread.")
    elif action == "submit":
        submit(store, args.kind, args.thread, lane=args.lane, session=args.session)
    elif action == "result":
        print(json.dumps(receipt(store, args.lane, args.key), ensure_ascii=False, indent=2))


def main(argv=None):
    args = parse(argv)
    try:
        command(args, ROOT)
        return 0
    except EOFError:
        return 1
    except KeyboardInterrupt:
        return 130
    except (Problem, OSError, ValueError, KeyError, RecursionError) as exc:
        label = str(exc) if isinstance(exc, Problem) else "local_error"
        print("TinyOps:", label, file=sys.stderr)
        return 1
