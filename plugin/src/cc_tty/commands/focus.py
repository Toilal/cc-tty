from __future__ import annotations

import argparse
import sys

from cc_tty import sessions, terminals
from cc_tty.commands._pick import one_session


def run(args: argparse.Namespace) -> int:
    session = one_session(args.session)
    if session is None:
        if args.session.startswith(("codex_", "codex-")):
            print(
                "cc-tty: no unique verified Codex tab. "
                "Launch with cc-tty codex and keep its status line enabled.",
                file=sys.stderr,
            )
        return 1
    return focus(session, args.session)


def focus(session: sessions.Session, label: str) -> int:
    if not terminals.backend().focus(session):
        if session.launch:
            print("cc-tty: could not verify the current Codex tab", file=sys.stderr)
            return 1
        print(
            f"cc-tty: no terminal found for '{label}'",
            file=sys.stderr,
        )
        return 1
    return 0
