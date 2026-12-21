"""What Codex's `config.toml` shows in its status line and terminal title."""

from __future__ import annotations

import ast
import importlib
import re
import sys
from pathlib import Path

from cc_tty import codex_title


def configured(key: str, home: Path, profile: str | None = None) -> list[str] | None:
    """The items set for `key` (`status_line`, `terminal_title`), None for Codex's
    own."""
    if profile and Path(profile).name == profile:
        if (fields := _items(home / f"{profile}.config.toml", key)) is not None:
            return fields
    return _items(home / "config.toml", key)


def title_shows_name(
    home: Path, profile: str | None = None, override: str | None = None
) -> bool:
    title = title_items(home, profile, override)
    return title is None or not codex_title.NAMES.isdisjoint(title)


def title_items(
    home: Path, profile: str | None = None, override: str | None = None
) -> list[str] | None:
    """`override`: the value a command line gives `tui.terminal_title`."""
    if override is not None:
        return re.findall(r"[\w-]+", override)
    return configured("terminal_title", home, profile)


def _items(path: Path, key: str) -> list[str] | None:
    """A list of field names set under `[tui]`, such as `status_line`."""
    try:
        text = path.read_text(encoding="utf-8")
        if sys.version_info >= (3, 11):
            toml = importlib.import_module("tomllib")
            fields = toml.loads(text).get("tui", {}).get(key)
        else:
            # Python 3.9/3.10 have no TOML parser. Support ordinary lists
            # of field names, including quoted strings and comments.
            section = re.search(r"(?ms)^\s*\[tui\]\s*(.*?)(?=^\s*\[|\Z)", text)
            setting = (
                re.search(rf"(?ms)^\s*{key}\s*=\s*(\[.*?\])", section[1])
                if section
                else re.search(rf"(?ms)^\s*tui\.{key}\s*=\s*(\[.*?\])", text)
            )
            fields = ast.literal_eval(setting[1]) if setting else None
        if isinstance(fields, list) and all(isinstance(item, str) for item in fields):
            return fields
    except (OSError, ValueError, SyntaxError, AttributeError, TypeError):
        pass
    return None
