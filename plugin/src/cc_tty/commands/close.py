from __future__ import annotations

import argparse
import functools
import os
import signal
import sys

from cc_tty import codex, procs, registry, runs, terminals
from cc_tty.commands._pick import one_session


def _mark_closed(session_id: str, cwd: str, config_dir: str | None, pid: int) -> None:
    """Record a deliberate end, so restore leaves it closed: in the hooks' registry
    and in the record of the tab cc-tty opened for it. Before anything is
    signalled: what a signalled session or tab records of its end leaves this one
    in place."""
    for record in runs.all_records():
        if record.key == session_id and record.running:
            # Several Codex tabs may have resumed this thread. Only the
            # launcher enclosing the selected TUI is about to be closed.
            if record.kind == "codex" and record.pid not in procs.tab_processes(pid):
                continue
            runs.mark_closed(record)
    if not session_id.startswith("run:"):
        registry.mark_closed(session_id, cwd, config_dir, pid)


def run(args: argparse.Namespace) -> int:
    session = one_session(args.session)
    if session is None:
        return 1
    if session.launch:
        print("cc-tty: close shared Codex from its own tab", file=sys.stderr)
        return 1
    if session.pid == procs.find_claude_pid() or (
        session.agent == "codex" and procs.has_ancestor(session.pid)
    ):
        print("cc-tty: refusing to close the session running this command.")
        return 1

    mark_closed = functools.partial(
        _mark_closed, session.session_id, session.cwd, session.config_dir, session.pid
    )
    label = session.name or session.session_id
    if not args.keep_shell:
        try:
            closed = terminals.backend().close(session, mark_closed)
        except terminals.Error as error:
            print(f"cc-tty: {error}.", file=sys.stderr)
            return 1
        if closed:
            print(f"Closed the terminal of '{label}'.")
            return 0
    if session.agent == "codex" and not codex.owns(session.pid, session.session_id):
        print(f"cc-tty: '{label}' is no longer running.", file=sys.stderr)
        return 1
    mark_closed()
    os.kill(session.pid, signal.SIGTERM)
    if args.keep_shell:
        print(f"Stopped '{label}'; its terminal stays open.")
    else:
        print(f"Stopped '{label}' (no terminal found).", file=sys.stderr)
    return 0
