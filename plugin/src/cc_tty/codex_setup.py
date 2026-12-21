"""One-time status line selection from the installed plugin's SessionStart."""

from __future__ import annotations

import hashlib
import importlib
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from types import ModuleType

from cc_tty import codex, locks, selfcmd, state

PROVIDER = 'status_line_provider = { server = "cc-tty", tool = "statusline" }'


def parser() -> ModuleType | None:
    """Python 3.9 and 3.10 have no TOML parser of their own."""
    try:
        return importlib.import_module(
            "tomllib" if sys.version_info >= (3, 11) else "tomli"
        )
    except ImportError:
        return None


def configure() -> None:
    home = codex.home()
    # Manual hooks and the standalone CLI don't provide an MCP status line.
    if selfcmd.SRC.parent.parent != home / "plugins/cache/cc-tty/cc-tty":
        return
    scope = hashlib.sha256(os.fsencode(home)).hexdigest()
    done = state.state_dir() / "codex" / scope / "statusline-configured"
    if done.exists():
        return
    with locks.exclusive(done.with_suffix(".lock"), 0):
        if not done.exists() and _select(home / "config.toml"):
            # Removing the setting later is a user choice, even across upgrades.
            state.touch(done)


def _select(path: Path) -> bool:
    toml = parser()
    if toml is None or path.is_symlink() or not path.is_file():
        return False
    original = path.read_bytes()
    text = original.decode("utf-8")
    config = toml.loads(text)
    if config.get("plugins", {}).get("cc-tty@cc-tty", {}).get("enabled") is not True:
        return False
    tui = config.setdefault("tui", {})
    if "status_line_provider" in tui:
        return True
    newline = "\r\n" if "\r\n" in text else "\n"
    section = re.search(
        r"(?m)^[ \t]*\[[ \t]*tui[ \t]*\][ \t]*(?:#[^\r\n]*)?(?:\r?\n|\Z)", text
    )
    if section:
        before, after = text[: section.end()], text[section.end() :]
    else:
        before, after = text + newline + "[tui]", ""
    if not before.endswith("\n"):
        before += newline
    updated = before + PROVIDER + newline + after
    # A header inside a multiline string must never be treated as a table.
    tui["status_line_provider"] = {"server": "cc-tty", "tool": "statusline"}
    if toml.loads(updated) != config:
        return False
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(updated.encode("utf-8"))
            handle.flush()
            if path.is_symlink() or path.read_bytes() != original:
                return False
            shutil.copymode(path, temp)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    return True
