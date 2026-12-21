from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from cc_tty import attention, procs, repos, runs, sessions
from cc_tty.commands._pick import as_session


def _where(session: sessions.Session) -> str:
    if session.repo is None:
        return session.cwd
    name = repos.repo_name(Path(session.repo))
    cwd = Path(session.cwd).resolve() if session.cwd else Path(session.repo)
    sub = cwd.relative_to(session.repo) if cwd.is_relative_to(session.repo) else cwd
    return name if sub == Path() else f"{name}/{sub}"


def run(args: argparse.Namespace) -> int:
    found: list[tuple[sessions.Session, str]] = [(s, s.agent) for s in sessions.live()]
    if not args.account:
        # A shell command can itself start an interactive Codex. Its
        # launcher and the session then select the same physical tab.
        with procs.snapshot():
            launchers = {
                (pid, s.terminal_id)
                for s, kind in found
                if kind == "codex"
                for pid in procs.tab_processes(s.pid)
            }
        found += [
            (as_session(r), "command")
            for r in runs.live("command")
            if (r.pid, r.terminal_id) not in launchers
        ]
    if args.repo:
        root = repos.repo_root(args.repo)
        found = [(s, k) for s, k in found if root and s.repo == str(root)]
    if args.account:
        found = [(s, k) for s, k in found if s.account and args.account in s.account]
    recorded = attention.all_recorded()
    states = {
        s.session_id: recorded[s.session_id].state if s.session_id in recorded else None
        for s, _ in found
    }
    if args.json:
        print(
            json.dumps(
                [
                    {**asdict(s), "kind": k, "state": states[s.session_id]}
                    for s, k in found
                ],
                indent=2,
            )
        )
        return 0
    if not found:
        print("No running session or cc-tty tab.")
        return 0

    own = sessions.caller([s for s, kind in found if kind != "command"])
    rows = [
        (
            "*" if own and s.pid == own.pid else " ",
            s.name or "-",
            "-" if kind == "command" else kind,
            s.account or ("?" if kind == "claude" else "-"),
            states[s.session_id] or "-",
            "yes" if s.in_supported_terminal else "-",
            str(s.pid),
            "command"
            if kind == "command"
            else s.session_id[:18]
            if kind == "codex"
            else s.session_id[:8],
            _where(s),
        )
        for s, kind in found
    ]
    header = (
        " ",
        "NAME",
        "AGENT",
        "ACCOUNT",
        "STATE",
        "TERMINAL",
        "PID",
        "SESSION",
        "WHERE",
    )
    widths = [max(len(r[i]) for r in [header, *rows]) for i in range(len(header) - 1)]
    for row in [header, *rows]:
        cells = [cell.ljust(width) for cell, width in zip(row, widths)]
        print("  ".join([*cells, row[-1]]).rstrip())
    return 0
