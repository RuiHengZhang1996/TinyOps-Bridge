"""Shared checks for public inputs and private, per-user state."""
import json
import os
from pathlib import Path
import re
import tempfile


class Problem(Exception):
    """Safe error label. Never include prompts, URLs, or subprocess output."""


def valid_key(value):
    # Job IDs become local filenames, including on Windows.
    return (isinstance(value, str)
            and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", value) is not None
            and not re.fullmatch(r"con|prn|aux|nul|com\d|lpt\d", value))


def valid_prompt(value):
    return (isinstance(value, str) and 0 < len(value) <= 12000 and bool(value.strip())
            and "\0" not in value and not re.search(r"[\ud800-\udfff]", value))


def data(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def save(path: Path, obj):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(data(obj))
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
