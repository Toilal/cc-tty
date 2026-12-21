"""Launch an interactive Codex client with a per-client status line marker."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from uuid import uuid4

from cc_tty import agents, bindings, codex, codex_config, marker, procs, state


def layout(args: list[str]) -> list[str]:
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
    fields = codex_config.configured("status_line", codex.home(), profile)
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
