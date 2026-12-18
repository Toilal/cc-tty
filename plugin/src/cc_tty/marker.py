"""Carry a per-client ID through Codex's status line snapshot.

The TUI only forwards known items. Their order survives /resume and stays
local to the client, unlike server environment or thread configuration.
"""

from __future__ import annotations

import json
import re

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


_PREFIX = ["thread-name", "thread-id", "thread-name"]
_LENGTH = len(_PREFIX) + 32


def _tag(token: str) -> list[str]:
    return _PREFIX + [_DIGITS[int(c, 16)] for c in token]


def override(token: str, fields: list[str] | None = None) -> str:
    return "tui.status_line=" + json.dumps(
        _tag(token) + (DEFAULT if fields is None else fields), separators=(",", ":")
    )


def options(args: list[str], token: str) -> list[str]:
    """Tag every explicit list in place, leaving precedence to Codex.

    A resume or fork option can supersede root configuration. Insert after
    the opening bracket so Codex still handles TOML quoting and comments.
    """
    result = list(args)
    prefix = json.dumps(_tag(token), separators=(",", ":"))[1:-1] + ","
    for i, word in enumerate(args):
        if word == "--":
            break
        if word in ("-c", "--config") and i + 1 < len(args):
            i += 1
            value = args[i]
        elif word.startswith("--config="):
            value = word[len("--config=") :]
        elif word.startswith("-c"):
            value = word[2:].removeprefix("=")
        else:
            continue
        if match := re.match(r"\s*tui\.status_line\s*=\s*\[", value):
            offset = match.end()
        elif table := re.match(r"\s*tui\s*=\s*\{", value):
            # A whole TUI table replaces earlier overrides, even when it
            # doesn't specify any fields. Skip strings in unrelated values.
            pattern = (
                r"""(?P<list>(?:status_line|"status_line"|'status_line')\s*=\s*\[)"""
                r"""|"(?:\\.|[^"\\])*"|'[^']*'"""
            )
            field = next((m for m in re.finditer(pattern, value) if m["list"]), None)
            if field is None:
                offset = table.end()
                fields = override(token).removeprefix("tui.")
                if not value[offset:].lstrip().startswith("}"):
                    fields += ","
                result[i] = (
                    args[i].removesuffix(value)
                    + value[:offset]
                    + fields
                    + value[offset:]
                )
                continue
            offset = field.end()
        else:
            continue
        result[i] = (
            args[i].removesuffix(value) + value[:offset] + prefix + value[offset:]
        )
    return result


def decode(items: list[str]) -> str | None:
    if len(items) < _LENGTH or items[: len(_PREFIX)] != _PREFIX:
        return None
    try:
        return "".join(
            f"{_DIGITS.index(item):x}" for item in items[len(_PREFIX) : _LENGTH]
        )
    except ValueError:
        return None


def visible(items: list[str]) -> list[str]:
    return items[_LENGTH:] if decode(items) else items
