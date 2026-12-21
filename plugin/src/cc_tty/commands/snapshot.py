from __future__ import annotations

import argparse
import json
from dataclasses import asdict

from cc_tty import layout, sessions, terminals


def run(args: argparse.Namespace) -> int:
    if args.show:
        saved = layout.snapshots()
        snapshot = saved[0] if saved else None
    else:
        terminal = terminals.backend()
        if not terminal.available():
            # The Codex tabs open are recorded all the same.
            sessions.live()
            return 1
        snapshot = layout.take(terminal)
    print(json.dumps(asdict(snapshot) if snapshot else None, indent=2))
    return 0
