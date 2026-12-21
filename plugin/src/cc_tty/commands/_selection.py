"""Interrupted (or closed) sessions and tabs picked by the options `list` and
`restore` share."""

from __future__ import annotations

import argparse
import os
import time
from datetime import datetime

from cc_tty import claude, restore, sessions


def candidates(args: argparse.Namespace) -> list[restore.Candidate]:
    """The sessions named (`restore.NoMatch` for a name that matches none), else
    the last batch, else with `--all` every one of the `--since` window."""
    since = restore.default_since(args.since)
    # Records the Codex tabs open now: what they show is not to restore.
    sessions.live()
    # No shutdown race left to wait out: Ghostty outlived whatever ended before now.
    restore.settle(min_age=0)
    if args.closed:
        found = restore.merge(
            restore.from_runs(since, closed=True, explicit=args.sessions),
            restore.from_registry(since, closed=True),
        )
    elif args.scan:
        found = restore.merge(
            restore.from_runs(since, explicit=args.sessions),
            restore.from_transcripts(since, restore.scan_config_dirs(args.config_dir)),
        )
    else:
        found = restore.merge(
            restore.from_runs(since, explicit=args.sessions),
            restore.from_registry(since, explicit=args.sessions),
        )
    found = restore.filter_account(restore.follow_parked(found), args.account)
    found = restore.filter_repo(found, args.repo)
    if args.sessions:
        found = restore.select(found, args.sessions)
    elif not args.all:
        if args.closed:
            # An empty Codex tab closed since is not what the user wants back.
            found = [c for c in found if restore.resumable(c)] or found
        found = restore.last_batch(found)
    return sorted(filter(restore.available, found), key=lambda c: c.interrupted_at)


def no_match(args: argparse.Namespace, missing: restore.NoMatch) -> str:
    kind = "closed" if args.closed else "interrupted"
    return (
        f"cc-tty: no {kind} session named or with id {missing.query!r} in the "
        f"last {args.since:g} hours (try --since, --closed or --scan)"
    )


def summaries(
    args: argparse.Namespace, candidates: list[restore.Candidate]
) -> dict[str, restore.Summary] | None:
    """Per session id, as `--summary` asks, else when they stopped long ago."""
    if args.summary is False or not candidates:
        return None
    found = {
        c.session_id: restore.summary(c)
        if _shown_whole(c)
        else restore.Summary(restore.summary(c).last_active)
        for c in candidates
    }
    return found if args.summary or restore.long_idle(found.values()) else None


def _shown_whole(candidate: restore.Candidate) -> bool:
    """Whether a session's last prompt and reply may be shown: always to the user
    in a terminal, to a Claude session only for its own account's sessions, its
    conversation never reading another account's."""
    if os.environ.get("CLAUDECODE") != "1":
        return True
    own = claude.resolve_config_dir(os.environ.get("CLAUDE_CONFIG_DIR"))
    return claude.resolve_config_dir(candidate.config_dir) == own


def format_time(timestamp: float) -> str:
    moment = datetime.fromtimestamp(timestamp)
    fmt = "%H:%M" if moment.date() == datetime.now().date() else "%Y-%m-%d %H:%M"
    return moment.strftime(fmt)


def _ago(timestamp: float) -> str:
    minutes = max(0, int(time.time() - timestamp) // 60)
    if minutes < 60:
        return f"{minutes} min ago"
    hours = minutes // 60
    return f"{hours} h ago" if hours < 48 else f"{hours // 24} days ago"


def excerpt(text: str, limit: int = 240) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def summary_lines(summary: restore.Summary) -> list[str]:
    lines = [
        f"last active: {format_time(summary.last_active)} ({_ago(summary.last_active)})"
    ]
    if summary.last_prompt:
        lines.append(f"asked: {excerpt(summary.last_prompt)}")
    if summary.last_reply:
        lines.append(f"replied: {excerpt(summary.last_reply)}")
    return lines
