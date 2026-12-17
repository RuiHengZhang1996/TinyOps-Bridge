"""Command-line entry point."""
from pathlib import Path
import sys


def configure_pipes():
    """Keep redirected text UTF-8 even on Windows with a legacy code page."""
    for stream in (sys.stdin, sys.stdout):
        if stream is not None and not stream.isatty():
            stream.reconfigure(encoding="utf-8", errors="strict")


if __name__ == "__main__":
    # The Windows launcher uses python -I to ignore user-site imports.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from tinyops.cli import main
    configure_pipes()
    sys.exit(main())
