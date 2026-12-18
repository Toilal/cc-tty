"""Launch an interactive Codex client with a per-client status line marker."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from uuid import uuid4

from cc_tty import agents, bindings, procs, state


def run(args: argparse.Namespace) -> int:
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
        exe = agents.executable("codex")
        # Respect an explicitly chosen profile, transport or config layer.
        # Overriding it could change the user's effective permissions.
        if os.getenv("CODEX_PROFILE") or any(
            flag.startswith(
                ("-p", "--profile", "--remote", "--no-daemon", "-c", "--config")
            )
            for flag in args.arguments
        ):
            print(
                "cc-tty: keeping explicit Codex configuration without shared tab focus",
                file=sys.stderr,
            )
            os.execv(exe, [exe, *args.arguments])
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
        state.write_json(
            bindings.path(token),
            {
                "root": pid,
                "start": start,
                "tty": tty,
                "surface": surface,
                "terminal": terminal,
                "at": time.time(),
            },
        )
        # MCP server overrides cause Codex to start a local server. An empty
        # named profile reaches the *existing* MCP provider through the TUI's
        # snapshot, even after /resume. No profile or config file is written.
        os.execve(
            exe,
            [
                exe,
                "--remote",
                "unix://",
                "--profile",
                f"cc-tty-{token}",
                *args.arguments,
            ],
            {**os.environ, "CC_TTY_CLIENT": token},
        )
    except OSError as error:
        print(f"cc-tty: {error}", file=sys.stderr)
        return 1
