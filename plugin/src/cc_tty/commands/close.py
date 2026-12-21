from __future__ import annotations

import argparse
import functools
import os
import signal
import sys

from cc_tty import agents, codex_tabs, procs, registry, runs, sessions, terminals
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


def _refused(session: sessions.Session) -> str | None:
    """Why the tab may not be closed: a command never closes the tab it runs in."""
    if session.launch:
        return "close shared Codex from its own tab"
    refusal = "refusing to close the session running this command"
    if session.pid == procs.find_claude_pid():
        return refusal
    if session.agent != "codex":
        return None
    if procs.has_ancestor(session.pid):
        return refusal
    # A command run by the shared daemon has no ancestor in the tab, only the id of
    # its conversation.
    if thread := os.getenv("CODEX_THREAD_ID"):
        if session.session_id == agents.CODEX_PREFIX + thread:
            return refusal
        if (
            session.session_id.startswith(agents.CODEX_TAB_PREFIX)
            and sessions.codex_caller() is None
        ):
            return (
                "refusing to close a Codex tab that may be the one running this "
                "command: its conversation is not known"
            )
    return None


def run(args: argparse.Namespace) -> int:
    session = one_session(args.session)
    if session is None:
        return 1
    if refusal := _refused(session):
        print(f"cc-tty: {refusal}.", file=sys.stderr)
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
    if session.agent == "codex" and not codex_tabs.still_runs(
        session.pid, session.session_id
    ):
        print(f"cc-tty: '{label}' is no longer running.", file=sys.stderr)
        return 1
    mark_closed()
    os.kill(session.pid, signal.SIGTERM)
    if args.keep_shell:
        print(f"Stopped '{label}'; its terminal stays open.")
    else:
        print(f"Stopped '{label}' (no terminal found).", file=sys.stderr)
    return 0
