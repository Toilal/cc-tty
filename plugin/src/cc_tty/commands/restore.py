from __future__ import annotations

import argparse
import os
import re
import shlex
import subprocess
import sys
from contextlib import ExitStack, suppress
from pathlib import Path

from cc_tty import (
    agents,
    layout,
    locks,
    names,
    naming,
    registry,
    repos,
    restore,
    runs,
    sessions,
    terminals,
)
from cc_tty.commands import _selection

# Above what the tabs of a large restore take to open, one after the other.
LOCK_TIMEOUT = 45.0
# What tells this session, which a daemon started here would give all of its own.
_OWN_ENV = re.compile(
    r"CLAUDE|CC_TTY_|GHOSTTY_SURFACE_ID$"
    r"|CODEX_(CI|SANDBOX|SANDBOX_NETWORK_DISABLED|SESSION_ID|THREAD_ID)$"
)


def _start_daemons(candidates: list[restore.Candidate]) -> None:
    """Start the shared daemon of each Codex home about to need it; where it does not
    start, its conversations run on a server of their own."""
    for home in {c.config_dir for c in candidates if c.shared and c.config_dir}:
        env = {k: v for k, v in os.environ.items() if not _OWN_ENV.match(k)}
        try:
            naming.start_daemon(
                agents.launch("codex", shared=True), {**env, "CODEX_HOME": home}
            )
        except (OSError, subprocess.SubprocessError):
            for c in candidates:
                if c.shared and c.config_dir == home:
                    c.shared = False
                    print(
                        f"{c.label}: Codex's shared daemon did not start, "
                        "resumed with --no-daemon",
                        file=sys.stderr,
                    )


def _name_codex(candidates: list[restore.Candidate], live: list[str | None]) -> None:
    """Each Codex tab comes back under the name it had, unless a session that runs, or
    another one restored, has it: one cc-tty gave then takes the next number."""
    claude = {c.title for c in candidates if c.agent != "codex"}
    codex = [c for c in candidates if c.agent == "codex"]
    taken = names.taken([*live, *claude])
    had = {c.title for c in codex}
    for c in codex:
        base = runs.clean_name(repos.name_for(c.cwd)) or "session"
        stem = names.stem(c.title, base) if c.title else base
        if stem and (not c.title or c.title in taken):
            c.title = names.unique(stem, {*taken, *had})
        taken.add(str(c.title))


def _record_for(candidate: restore.Candidate) -> runs.RunRecord:
    """The tab's record: the one cc-tty opened it with, else a new one, so the
    restored tab is remembered and under control too. A Claude tab resumes its
    session, unless no session took its first prompt: it then starts as it first
    did, with that prompt."""

    if candidate.agent == "codex":
        record = runs.create(
            "codex",
            candidate.cwd,
            shlex.join(agents.resume("codex", candidate.session_id, candidate.shared)),
            name=candidate.title,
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
            restore.preserve_close(previous)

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
                    print(f"skipped {c.label}: {error}", file=sys.stderr)
                    continue
            candidates.append(c)
        else:
            print(f"skipped {c.label}: {c.cwd} no longer exists", file=sys.stderr)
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
        saved = [r for key in threads if (r := registry.get(key))]
        for record in saved:
            if record.claude_pid and record.proc_start:
                # Snapshots taken before its conversation was known.
                own = agents.codex_tab(record.claude_pid, record.proc_start)
                aliases[own] = record.session_id
        for tab in runs.all_records():
            if tab.kind != "command":
                continue
            if tab.session_id:
                if tab.session_id in threads:
                    aliases[tab.key] = tab.session_id
                continue
            matches = [r.session_id for r in saved if runs.hosted_codex(tab, r)]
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
    _start_daemons(candidates)
    # Read before the lock, which names a Codex tab found nameless too.
    live = [s.name for s in sessions.live()]
    with ExitStack() as stack:
        # Named all the same when another command holds the lock.
        with suppress(OSError):
            stack.enter_context(names.allocation_lock())
        _name_codex(candidates, live)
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
