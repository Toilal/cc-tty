"""Launch an interactive Codex client with a per-client status line marker."""

from __future__ import annotations

import argparse
import ast
import importlib
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

from cc_tty import agents, bindings, codex, marker, procs, state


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


def configured(key: str, args: list[str]) -> list[str] | None:
    profile = os.getenv("CODEX_PROFILE")
    for i, word in enumerate(args):
        if word == "--":
            break
        if word in ("-p", "--profile") and i + 1 < len(args):
            profile = args[i + 1]
        elif word.startswith("--profile="):
            profile = word.partition("=")[2]
        elif word.startswith("-p"):
            profile = word[2:].removeprefix("=")
    home = codex.home()
    if profile and Path(profile).name == profile:
        if (fields := _items(home / f"{profile}.config.toml", key)) is not None:
            return fields
    return _items(home / "config.toml", key)


def layout(args: list[str]) -> list[str]:
    fields = configured("status_line", args)
    return marker.DEFAULT if fields is None else fields


def run(args: argparse.Namespace) -> int:
    keys = args.arguments[:1] == ["--keys"]
    if keys:
        args.arguments = args.arguments[1:]
    surface = os.getenv("GHOSTTY_SURFACE_ID")
    terminal = os.getenv("TERM_PROGRAM")
    pid = os.getpid()
    tty = procs.tty_of(pid)
    start = procs.proc_start(pid)
    if (
        not tty
        or not start
        or not procs.in_supported_terminal(surface, terminal)
        or (procs.LINUX and not surface)
        or os.getenv("TMUX")
        or os.getenv("STY")
    ):
        print("cc-tty: run cc-tty codex directly in a Ghostty tab", file=sys.stderr)
        return 1
    try:
        options = args.arguments
        if "--" in options:
            options = options[: options.index("--")]
        if any(
            flag in ("--remote", "--no-daemon") or flag.startswith("--remote=")
            for flag in options
        ):
            print(
                "cc-tty: keeping explicit Codex configuration without shared tab focus",
                file=sys.stderr,
            )
            exe = agents.executable("codex")
            os.execv(exe, [exe, *args.arguments])
        if keys and not (
            os.isatty(0) and os.isatty(1) and os.ttyname(0) == os.ttyname(1)
        ):
            print(
                "cc-tty: --keys requires stdin and stdout on the same terminal",
                file=sys.stderr,
            )
            return 1
        exe = agents.executable("codex")
        # --remote does not bootstrap a missing daemon. Starting an existing
        # server is a no-op, leaving other clients connected.
        status = subprocess.run(
            [exe, "app-server", "daemon", "start"],
            stdout=subprocess.DEVNULL,
            check=False,
        )
        if status.returncode:
            return 1
        token = uuid4().hex
        bindings.cleanup()
        launch: dict[str, object] = {
            "root": pid,
            "start": start,
            "tty": tty,
            "surface": surface,
            "terminal": terminal,
            "at": time.time(),
        }
        argv = [
            exe,
            "--remote",
            "unix://",
            "-c",
            marker.override(token, layout(options)),
            *marker.options(args.arguments, token),
        ]
        env = {**os.environ, "CC_TTY_CLIENT": token}
        if keys:
            from cc_tty import codex_keys

            return codex_keys.run(token, launch, argv, env)
        state.write_json(bindings.path(token), launch)
        os.execve(exe, argv, env)
    except OSError as error:
        print(f"cc-tty: {error}", file=sys.stderr)
        return 1
