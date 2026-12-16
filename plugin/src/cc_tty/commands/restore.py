from __future__ import annotations

import argparse
import shlex
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path

from cc_tty import agents, layout, locks, registry, restore, runs, terminals
from cc_tty.commands import _selection

# Above what the tabs of a large restore take to open, one after the other.
LOCK_TIMEOUT = 45.0


def _record_for(candidate: restore.Candidate) -> runs.RunRecord:
    """The tab's record: the one cc-tty opened it with, else a new one, so the
    restored tab is remembered and under control too. A Claude tab resumes its
    session, unless no session took its first prompt: it then starts as it first
    did, with that prompt."""

    if candidate.agent == "codex":
        record = runs.create(
            "codex",
            candidate.cwd,
            shlex.join(agents.resume("codex", candidate.session_id)),
            name=candidate.title or f"codex-{Path(candidate.cwd).name}",
            session_id=candidate.session_id,
            config_dir=candidate.config_dir,
            save=False,
        )
        record.reopen()
        record.save()
        return record

    if candidate.manual_only and candidate.run_id:
        previous = runs.get(candidate.run_id)
        if previous and previous.end_reason in registry.CLOSED_END_REASONS:
            # Keep the original close as evidence for the overlapping thread.
            # Running the command explicitly is a separate launch.
            fresh = runs.create(
                "command",
                previous.cwd,
                previous.command,
                name=previous.name,
                account=previous.account,
                save=False,
            )
            fresh.ambiguous_exit = True
            fresh.reopen()
            fresh.save()
            return fresh

    def reopen(record: runs.RunRecord) -> bool:
        if record.kind == "claude" and record.prompt is not None:
            record.session_id = record.config_dir = None
        elif candidate.manual_only:
            # Reopening clears the old terminal identity before the tab starts.
            record.ambiguous_exit = True
        elif record.kind == "claude":
            record.command = restore.resume_claude_command(candidate)
            record.session_id = candidate.resumes
            record.config_dir = candidate.config_dir
        record.reopen()
        return True

    known = runs.update(candidate.run_id, reopen) if candidate.run_id else None
    if known is not None:
        return known
    record = runs.create(
        "claude",
        candidate.cwd,
        "",
        name=candidate.title or candidate.session_id[:8],
        save=False,
    )
    reopen(record)
    record.save()
    return record


def _give_up(records: list[runs.RunRecord]) -> None:
    """The tabs that did not open are to restore again, without waiting."""
    for record in records:
        runs.forget_reopening(record.run_id)


def _print_line(candidate: restore.Candidate) -> str:
    if candidate.agent == "codex":
        return restore.resume_command(candidate)
    record = runs.get(candidate.run_id) if candidate.run_id else None
    if record is not None and (record.kind == "command" or record.prompt is not None):
        return f"cd {shlex.quote(record.cwd)} && {record.command_line}"
    return restore.resume_command(candidate)


def _caller_window_alone(terminal: terminals.Backend) -> bool:
    """Whether the window this runs from holds only the tab that runs it, as a
    window opened after a reboot to ask for the restore does."""
    try:
        return terminal.caller_window_tabs() == 1
    except (OSError, subprocess.SubprocessError, terminals.Error):
        return False


def _report(here: int, elsewhere: list[list[str]]) -> str:
    parts = []
    if here:
        parts.append(f"{here} tab(s) in the current window")
    if elsewhere:
        count = sum(len(w) for w in elsewhere)
        parts.append(f"{count} tab(s) in {len(elsewhere)} new window(s)")
    return f"Restoring {', '.join(parts)}."


def run(args: argparse.Namespace) -> int:
    """One restore at a time, from choosing the sessions to opening their tabs: a
    second one would choose them too."""
    with ExitStack() as stack:
        try:
            stack.enter_context(
                locks.exclusive(registry.state_dir() / "restore.lock", LOCK_TIMEOUT)
            )
        except locks.Held:
            print(
                f"cc-tty: another restore is still running after {LOCK_TIMEOUT:g} s.",
                file=sys.stderr,
            )
            return 1
        return _restore(args)


def _restore(args: argparse.Namespace) -> int:
    try:
        chosen = _selection.candidates(args)
    except restore.NoMatch as missing:
        print(_selection.no_match(args, missing), file=sys.stderr)
        return 1
    candidates = []
    for c in chosen:
        if Path(c.cwd).is_dir():
            if c.agent == "codex":
                try:
                    agents.resume("codex", c.session_id)
                except OSError as error:
                    print(f"skipped {c.session_id}: {error}", file=sys.stderr)
                    continue
            candidates.append(c)
        else:
            print(f"skipped {c.session_id}: {c.cwd} no longer exists", file=sys.stderr)
    if not candidates:
        print("No interrupted session to restore.")
        return 0
    if (summaries := _selection.summaries(args, candidates)) is not None:
        for c in candidates:
            print(f"{c.agent}  {c.title or c.session_id}  {c.cwd}", file=sys.stderr)
            for line in _selection.summary_lines(summaries[c.session_id]):
                print(f"    {line}", file=sys.stderr)

    # Their windows and tab order, as the last snapshots before the crash had them.
    threads = {c.session_id for c in candidates if c.agent == "codex"}
    aliases = {}
    if threads:
        saved = [registry.get(key) for key in threads]
        for tab in runs.all_records():
            if tab.kind != "command":
                continue
            if tab.session_id:
                if tab.session_id in threads:
                    aliases[tab.key] = tab.session_id
                continue
            matches = [r.session_id for r in saved if r and runs.hosted_codex(tab, r)]
            if len(matches) == 1:
                aliases[tab.key] = matches[0]
    windows = layout.arrange(candidates, lambda c: c.session_id, aliases=aliases)
    terminal = terminals.backend()
    target = args.target or "new-window"
    if target != "print" and not terminal.available():
        print(
            "The terminal cannot be driven here: printing the commands.",
            file=sys.stderr,
        )
        target = "print"

    if target == "print" or args.dry_run:
        print("\n".join(_print_line(c) for c in layout.flatten(windows)))
        return 0
    records = [[_record_for(c) for c in w] for w in windows]
    commands = [[runs.tab_command(r) for r in w] for w in records]
    here: list[str] = []
    elsewhere = commands
    if target == "current-window":
        here, elsewhere = layout.flatten(commands), []
    elif args.target is None and _caller_window_alone(terminal):
        # The window that asked gets the first window's tabs, the others new ones.
        here, elsewhere = commands[0], commands[1:]
    try:
        if here:
            terminal.focus_caller()
            terminal.open_tabs(here, "current-window")
        for window in elsewhere:
            terminal.open_tabs(window, "new-window")
    except terminals.Error as error:
        _give_up(layout.flatten(records))
        print(f"cc-tty: {error}.", file=sys.stderr)
        return 1
    print(_report(len(here), elsewhere))
    return 0
