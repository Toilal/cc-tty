from __future__ import annotations

import argparse
import sys

from cc_tty import attention, procs, sessions, state
from cc_tty.waiting import roster, watcher


def run(args: argparse.Namespace) -> int:
    if not state.is_id(args.session):
        print(f"cc-tty: not a session id: {args.session!r}", file=sys.stderr)
        return 2
    # Run by the mod as the session's state changes: never fail it.
    try:
        # Off Linux, one table of the processes answers for the whole command.
        with procs.snapshot():
            _signal(args)
    except OSError as error:
        print(f"cc-tty: {error}", file=sys.stderr)
    return 0


def _signal(args: argparse.Namespace) -> None:
    session_id = sessions.canonical_id(args.session)
    live = sessions.live()
    tab = next((s for s in live if s.session_id == session_id), None)
    attention.signal(
        session_id,
        args.state,
        bell=args.bell and not (args.unless_focused and _focused(session_id, live)),
        auto_switch=attention.auto_switch_setting(args.auto_switch or ""),
        delay=args.delay,
        claude_pid=tab.pid if tab and tab.in_supported_terminal else None,
    )
    in_supported_terminal = (
        tab.in_supported_terminal if tab else attention.in_supported_terminal()
    )
    # The watcher lists the sessions for the band, switching or not.
    if in_supported_terminal:
        if args.order:
            roster.set_order(args.order)
        attention.remember_options(
            args.notify, args.auto_switch, args.delay, args.hand_over
        )
        roster.note_state(session_id, args.state)
        watcher.ensure_watching()


def _focused(session_id: str, live: list[sessions.Session]) -> bool:
    """Whether the session's terminal has the keyboard, the user before it."""
    from cc_tty import terminals

    title = terminals.backend().focused_title()
    return roster.focused_session(title, live) == session_id
