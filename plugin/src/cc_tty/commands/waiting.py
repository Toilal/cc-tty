from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime

from cc_tty import attention, redact, sessions, terminals
from cc_tty.waiting import files, lock, moves, roster, watcher

_DURATION = re.compile(r"^(\d+)\s*([smhd]?)$")
_UNIT_SECONDS = {"": 60, "s": 1, "m": 60, "h": 3600, "d": 86400}


def duration_seconds(text: str) -> float | None:
    """`30` (minutes), `90s`, `30m`, `2h`, `1d`."""
    found = _DURATION.match(text.strip().lower())
    return int(found.group(1)) * _UNIT_SECONDS[found.group(2)] if found else None


def _status() -> None:
    until = files.paused_until()
    if until is not None:
        print(f"Paused until {datetime.fromtimestamp(until):%H:%M}.")
    walked = files.by_hand_until()
    if walked is not None:
        print(
            f"Paused until {datetime.fromtimestamp(walked):%H:%M}: you walked the "
            "band yourself (`waiting resume` to switch again now)."
        )
    print("Watching." if lock.is_watching() else "Not watching (queue empty).")
    queued = roster.queue(sessions.live(), attention.all_recorded())
    if not queued:
        print("No session is waiting for you.")
    for entry in queued:
        what = "waits for your answer" if entry.state == attention.WAITING else "done"
        if entry.session.agent == "codex" and entry.state == attention.WAITING:
            what = "approval requested"
        print(
            f"  {entry.name}: {what} since {datetime.fromtimestamp(entry.since):%H:%M}"
        )


def run(args: argparse.Namespace) -> int:
    if args.action == "cancel":
        files.cancel(args.value or "")
    elif args.action == "log":
        lines = files.events(40)
        if not args.full:
            lines = [redact.text(line) for line in lines]
        print("\n".join(lines) or "Nothing logged yet.")
    elif args.action == "pause":
        seconds = duration_seconds(args.value or "60m")
        if seconds is None:
            print(f"cc-tty: not a duration: {args.value}", file=sys.stderr)
            return 2
        files.pause(seconds)
        until = datetime.fromtimestamp(files.paused_until() or 0)
        print(f"Auto switch paused until {until:%H:%M}.")
    elif args.action == "resume":
        files.resume()
        watcher.ensure_watching()
        print("Auto switch resumed.")
    elif args.action in ("back", "forward"):
        step = -1 if args.action == "back" else 1
        start = sessions.canonical_id(args.value) if args.value else None
        name = moves.walk(terminals.backend(), step, start, pause=args.pause)
        where = f" from {args.value[:8]}" if args.value else ""
        files.log_event(f"walk {args.action}{where}: {name or 'nowhere to go'}")
        if name is None:
            print(f"cc-tty: nothing to go {args.action} to", file=sys.stderr)
            return 1
        print(f"Now on {name}.")
    elif args.action == "to":
        if not args.value or not args.from_session:
            print("cc-tty: waiting to SESSION --from SESSION", file=sys.stderr)
            return 2
        start = sessions.canonical_id(args.from_session)
        name = moves.go(
            terminals.backend(), args.value, start, pause=args.pause, answer=args.answer
        )
        files.log_event(f"go from {start[:8]} to: {name or 'gone'}")
        if name is None:
            print(f"cc-tty: cannot bring {args.value} to the front", file=sys.stderr)
            return 1
        print(f"Now on {name}.")
    elif args.action == "reload":
        files.ask_reload()
        print("Every session with the band reloads its plugins within a second.")
    elif args.action == "id":
        print(sessions.canonical_id(args.value or ""))
    elif args.action == "start":
        if args.order:
            roster.set_order(args.order)
        attention.remember_options(
            args.notify, args.auto_switch, args.delay, args.hand_over
        )
        if args.session:
            attention.set_options(
                sessions.canonical_id(args.session),
                args.auto_switch,
                args.delay,
            )
        watcher.ensure_watching()
    elif args.action == "where":
        print(files.state_dir())
    else:
        _status()
    return 0
