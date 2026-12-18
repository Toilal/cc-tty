"""Carry a per-client ID through Codex's status line snapshot.

The TUI only forwards known items. Their order survives /resume and stays
local to the client, unlike server environment or thread configuration.
"""

from __future__ import annotations

import json

DEFAULT = ["model-with-reasoning", "current-dir", "thread-name"]
_DIGITS = [
    "model",
    "reasoning",
    "model-with-reasoning",
    "current-dir",
    "context-used",
    "context-remaining",
    "project-name",
    "hostname",
    "run-state",
    "permissions",
    "approval-mode",
    "used-tokens",
    "thread-name",
    "total-input-tokens",
    "total-output-tokens",
    "thread-id",
]


def override(token: str) -> str:
    items = DEFAULT + [_DIGITS[int(c, 16)] for c in token]
    return "tui.status_line=" + json.dumps(items, separators=(",", ":"))


def decode(items: list[str]) -> str | None:
    if len(items) != len(DEFAULT) + 32 or items[: len(DEFAULT)] != DEFAULT:
        return None
    try:
        return "".join(f"{_DIGITS.index(item):x}" for item in items[len(DEFAULT) :])
    except ValueError:
        return None
