"""Focus the exact session chosen from ps without resolving human names."""

from __future__ import annotations

import argparse
import sys

from cc_tty import sessions
from cc_tty.commands.focus import focus


def run(args: argparse.Namespace) -> int:
    matches = [
        s for s in sessions.live(selected_pid=args.pid) if s.session_id == args.session
    ]
    if len(matches) != 1 or matches[0].pid != args.pid:
        print(
            "cc-tty: refresh the session list and select one live session",
            file=sys.stderr,
        )
        return 1
    return focus(matches[0], args.session)
