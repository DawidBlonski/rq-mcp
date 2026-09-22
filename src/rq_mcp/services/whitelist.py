"""Loads the enqueue-able task whitelist from a TOML config file.

Format (see examples/task_whitelist.toml for a complete example):

    [[functions]]
    name = "myapp.tasks.send_email"
    description = "Send a templated email"

      [[functions.args]]
      name = "to"
      type = "str"

`enqueue_task` (RQ-102) only ever accepts a `func_name` present in this
whitelist -- the whitelist is the sole gate against enqueueing arbitrary
dotted paths.

Fails closed, never raises: no `path`, a missing file, or a TOML parse
error all just mean "nothing is whitelisted" (an empty list) rather than
crashing a write-mode server over a whitelist misconfiguration. A
malformed individual entry (missing the required `name` field) is
skipped rather than invalidating the whole file, for the same reason.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any


def load_whitelist(path: str | None) -> list[dict[str, Any]]:
    """Load and validate the task whitelist from `path`.

    Returns a list of `{"name", "description", "args"}` dicts, `[]` if
    `path` is None, the file doesn't exist, or it fails to parse.
    """
    if not path:
        return []

    file_path = Path(path)
    if not file_path.exists():
        return []

    try:
        with file_path.open("rb") as f:
            data = tomllib.load(f)
    except tomllib.TOMLDecodeError:
        return []

    entries = data.get("functions", [])
    if not isinstance(entries, list):
        return []

    validated: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("name"):
            continue
        validated.append(
            {
                "name": entry["name"],
                "description": entry.get("description", ""),
                "args": entry.get("args", []),
            }
        )
    return validated
