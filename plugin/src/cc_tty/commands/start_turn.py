from __future__ import annotations

import argparse
import json
import sys

from cc_tty import codex_turns, sessions


def run(args: argparse.Namespace) -> int:
    session = next((s for s in sessions.live() if s.session_id == args.session), None)
    if session is None:
        print("cc-tty: its tab is closed", file=sys.stderr)
        return 1
    try:
        turn = codex_turns.start(session, args.prompt)
    except OSError as error:
        print(f"cc-tty: {error}", file=sys.stderr)
        return 1
    print(json.dumps({"turn": turn}))
    return 0
