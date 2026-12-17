"""Run a local round trip with both CLI adapters, without invoking a model."""
from pathlib import Path
from tempfile import TemporaryDirectory

from .claude_cli import ClaudeCLI
from .cli import configure, enqueue, load_config
from .codex import Codex
from .common import Problem
from .queue import Worker, receipt, single


def demo():
    with TemporaryDirectory() as temp:
        root = Path(temp)
        configure(root)
        store, folder = load_config(root)
        print("1. Created a temporary SQLite queue.")
        for lane, adapter, field in (
            ("codex", Codex, "threads"),
            ("claude-cli", ClaudeCLI, "sessions"),
        ):
            home = folder / lane
            enqueue(store, lane, "sample", "list")
            with single(home):
                worker = Worker(store, lane, home, adapter(home).execute)
                worker.poll()
                result = receipt(store, lane, "sample")
                if result["state"] != "done" or result.get(field) != []:
                    raise Problem("demo_failed")
                print(f"   {lane} verified an empty list of {field}.")
                if worker.poll() is not None:
                    raise Problem("unexpected_replay")
        print("2. Verified both receipts and polled again. No duplicate dispatch.")
