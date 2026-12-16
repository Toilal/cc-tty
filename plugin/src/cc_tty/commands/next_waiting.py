from __future__ import annotations

import argparse
import sys
from datetime import datetime

from cc_tty import attention, procs, sessions, terminals
from cc_tty.waiting import roster


def run(args: argparse.Namespace) -> int:
    """Goes to the first session of the queue other than this one, marking it
    visited as a switch does: the next call goes to the one after."""
    tui = procs.codex_tui()
    own_pid = tui[0] if tui else procs.find_claude_pid()
    live = sessions.live()
    states = attention.all_recorded()
    own = next((s.session_id for s in live if s.pid == own_pid), None)
    for entry in roster.queue(live, states, leaving_out=own):
        session = entry.session
        if terminals.backend().focus(session):
            attention.mark_served(session.session_id, states[session.session_id])
            since = datetime.fromtimestamp(entry.since).strftime("%H:%M")
            what = (
                "waits for your answer"
                if entry.state == attention.WAITING
                else "finished its turn"
            )
            if session.agent == "codex" and entry.state == attention.WAITING:
                what = "requested approval"
            print(f"'{entry.name}' {what} (since {since}).")
            return 0
        print(
            f"cc-tty: no terminal found for '{session.name}'",
            file=sys.stderr,
        )
    print("No session is waiting for you.")
    return 0
