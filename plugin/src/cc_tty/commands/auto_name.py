from __future__ import annotations

import argparse
import os
import re
import sys
import time
from pathlib import Path

from cc_tty import names, procs, registry, repos, runs, sessions

# The mod asks as the session starts, alongside the SessionStart hook that
# records how it started.
START_RECORD_WAIT_SECONDS = 2.0


def is_default_name(name: str, cwd: str) -> bool:
    """Whether `name` is the one Claude Code gives a session by itself: its
    directory's name and a short hex suffix (`myapp-03`, `myapp-4c`)."""
    return re.fullmatch(rf"{re.escape(Path(cwd).name)}-[0-9a-f]+", name) is not None


def _tab_run_id(claude_pid: int | None) -> str | None:
    """The run of the tab cc-tty opened that this session runs in, if any."""
    if run_id := os.environ.get(runs.RUN_ID_ENV):
        return run_id
    return procs.environ_var(claude_pid, runs.RUN_ID_ENV) if claude_pid else None


def _start_record(wait: float) -> registry.SessionRecord | None:
    deadline = time.monotonic() + wait
    while True:
        record = registry.own_record()
        if record is not None or time.monotonic() >= deadline:
            return record
        time.sleep(0.1)


def suggested_name(cwd: str | None = None, wait: float = 0.0) -> str | None:
    """The name for this Claude session: its repository's (else its directory's),
    numbered when taken; None when it already has a name of its own (not Claude
    Code's default one), its start hook recorded a resumed or forked conversation,
    or it runs in a Claude tab cc-tty opened (named or resumed there). In a command
    tab cc-tty opened (`claude` run there), the tab's name, when it was given one.
    `wait` is how long to wait for that start record."""
    if os.environ.get("CC_TTY_AUTO_NAME") == "0":
        return None
    own_pid = procs.find_claude_pid()
    tab: runs.RunRecord | None = None
    if run_id := _tab_run_id(own_pid):
        tab = runs.get(run_id)
        if tab is None or tab.kind != "command":
            return None
    record = _start_record(wait) if own_pid else None
    if record is not None and record.start_source not in (None, "startup"):
        return None
    with names.allocation_lock():
        return _allocate(own_pid, tab, cwd)


def _allocate(
    own_pid: int | None, tab: runs.RunRecord | None, cwd: str | None
) -> str | None:
    live = sessions.live()
    own = next((s for s in live if s.pid == own_pid), None)
    if own is not None and own.name and not is_default_name(own.name, own.cwd):
        return None
    directory = Path(cwd or (own.cwd if own else "") or os.getcwd())
    if tab is not None and tab.name != runs.default_name(tab.command):
        name = tab.name
    else:
        name = repos.name_for(directory)
    if not name:
        return None
    others = (s.name for s in live if s.pid != own_pid)
    name = names.unique(name, names.taken(others, but=own_pid))
    if own_pid:
        names.reserve("claude", own_pid, name)
    return name


def run(args: argparse.Namespace) -> int:
    try:
        name = suggested_name(args.directory, wait=START_RECORD_WAIT_SECONDS)
    except OSError as error:
        print(f"cc-tty: {error}", file=sys.stderr)
        return 1
    if name:
        print(name)
    return 0
