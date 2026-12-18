"""Hand a task over to another Claude session, in a new or an existing Ghostty tab."""

from __future__ import annotations

import os
import shlex
from collections.abc import Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from itertools import count
from pathlib import Path

from cc_tty import (
    accounts,
    agents,
    claude,
    locks,
    procs,
    registry,
    repos,
    runs,
    sessions,
)


@dataclass
class Route:
    root: str | None
    sessions: list[sessions.Session]
    temporary: bool = False
    # Where a new session on the repository starts (`repos.session_directory`).
    directory: str | None = None
    codex_open: bool = False


def route(path: str) -> Route:
    """The repository holding `path` and the other sessions running in it."""
    root = repos.repo_root(path)
    if root is None:
        return Route(root=None, sessions=[])
    own_pid = procs.find_claude_pid()
    found = [s for s in sessions.live() if s.repo == str(root) and s.pid != own_pid]
    directory = repos.session_directory(path) or root
    return Route(
        root=str(root),
        sessions=[s for s in found if s.agent == "claude"],
        codex_open=any(s.agent == "codex" for s in found),
        temporary=repos.is_temporary(directory),
        directory=str(directory),
    )


def allocation_lock() -> AbstractContextManager[None]:
    return locks.exclusive(registry.state_dir() / "allocation.lock", 15)


def claim_lock() -> AbstractContextManager[None]:
    """Only for the final expiry check and publishing or observing a PID."""
    return locks.exclusive(registry.state_dir() / "claim.lock", 15)


def taken_names(live: list[sessions.Session]) -> list[str | None]:
    """Reserve between plan publication and exec, then for the launcher lifetime."""
    names = [s.name for s in live]
    held = runs.opening_names()
    for tab in runs.all_records():
        if tab.kind == "command" or tab.ended_at is not None:
            continue
        if tab.pending_launch(held) or tab.awaited:
            names.append(tab.name)
            continue
        if tab.kind == "codex" and tab.pid is None:
            # A launcher may have passed its own expiry check just before
            # this scan. Wait for its PID to be visible before reusing a name.
            with claim_lock():
                tab = tab.reload()
        if tab.running:
            names.append(tab.name)
    return names


def unique_session_name(base: str, taken: Iterable[str | None]) -> str:
    """`base`, or `base2`, `base3`… when a running session already has that name."""
    names = set(taken)
    if base not in names:
        return base
    return next(f"{base}{n}" for n in count(2) if f"{base}{n}" not in names)


def opener(
    live: list[sessions.Session], handed_over_by: str | None = None
) -> sessions.Session | None:
    """The live session a new one is opened from: the one handing it a task, else
    the Claude session this process runs in; None when neither runs."""
    if handed_over_by:
        return next((s for s in live if s.session_id == handed_over_by), None)
    own_pid = procs.find_claude_pid()
    return next((s for s in live if s.pid == own_pid), None) if own_pid else None


def session_name_for(
    directory: Path,
    handed_over_by: str | None = None,
    live: list[sessions.Session] | None = None,
) -> str:
    """The name of a new session in `directory`: its repository's, after the name of
    the live session `handed_over_by` when it hands the new one a task on another
    repository (`web > api`), numbered when taken."""
    live = sessions.live() if live is None else live
    name = repos.name_for(directory)
    parent = opener(live, handed_over_by) if handed_over_by else None
    if parent is not None and not _same_repository(directory, parent.cwd):
        name = f"{parent.name or repos.name_for(parent.cwd)} > {name}"
    return unique_session_name(runs.clean_name(name) or "session", taken_names(live))


def _same_repository(directory: str | Path, other: str | Path) -> bool:
    root, other_root = repos.repo_root(directory), repos.repo_root(other)
    if root is None and other_root is None:
        return Path(directory).resolve() == Path(other).resolve()
    return root == other_root


def claude_command(
    directory: Path, name: str | None = None, remote_control: bool = False
) -> str:
    """The shell command starting a new Claude session in `directory`, to which
    the tab's record adds the session's first prompt (`RunRecord.command_line`);
    with `remote_control`, the session starts with Remote Control on, under its
    name.

    It starts on the account `pinned_account` gives.
    """
    command = shlex.join(agents.launch("claude", name, remote_control))
    account = pinned_account(directory)
    if account is None:
        return command
    return f"{claude.account_env(account or None)} && {command}"


def pinned_account(directory: Path) -> str | None:
    """The Claude config dir a session or command cc-tty starts in `directory` runs
    on: this process's when `keeps_account()` ("" for the default account), else
    the one a new terminal there would pick (an account switcher's shell hook,
    direnv: see `accounts`); None pins none."""
    if keeps_account():
        return os.environ.get("CLAUDE_CONFIG_DIR") or ""
    return accounts.new_terminal_config_dir(directory)


def keeps_account() -> bool:
    """Whether new sessions start on this process's account: CC_TTY_SAME_ACCOUNT
    (1 or 0) when set, else the plugin's `same_account` option for this session."""
    if (forced := os.environ.get("CC_TTY_SAME_ACCOUNT")) is not None:
        return forced == "1"
    record = registry.own_record()
    option = record.plugin_options.get("same_account") if record else None
    return option in ("true", "1")
