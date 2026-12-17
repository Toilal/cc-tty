"""Running interactive sessions on this machine, across config dirs, with their tab."""

from __future__ import annotations

import contextlib
import os
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path

from cc_tty import agents, claude, codex, procs, registry, repos


@dataclass
class Session:
    session_id: str
    pid: int
    cwd: str
    name: str | None
    account: str | None
    config_dir: str | None
    repo: str | None
    terminal_id: str | None
    in_supported_terminal: bool = False
    started_at: float = 0.0
    remote_control: bool = False
    handed_over_by: str | None = None
    agent: agents.Agent = "claude"


def known_config_dirs() -> list[str | None]:
    dirs: list[str | None] = [None, *claude.extra_config_dirs()]
    dirs += registry.config_dirs()
    return list(dict.fromkeys(dirs))


def live(*, unique_owners: bool = False) -> list[Session]:
    """Interactive Claude Code and Codex sessions."""
    with procs.snapshot():
        entries = claude.live_sessions(known_config_dirs())
        found: dict[str, Session] = {}
        ambiguous: set[str] = set()
        # Within the snapshot: off Linux it tells each process's start, by which
        # its environment is kept from one call to the next.
        for entry in entries:
            if entry.session_id.startswith(agents.CODEX_PREFIX) or entry.kind not in (
                None,
                "interactive",
            ):
                continue
            if entry.session_id in found:
                # The same process can appear through multiple config paths.
                # A second PID makes exact tab selection unsafe regardless of
                # which record happened to be listed first.
                if unique_owners and found[entry.session_id].pid != entry.pid:
                    ambiguous.add(entry.session_id)
                continue
            root = repos.repo_root(entry.cwd) if entry.cwd else None
            surface = procs.environ_var(entry.pid, "GHOSTTY_SURFACE_ID")
            terminal = procs.environ_var(entry.pid, "TERM_PROGRAM")
            in_supported_terminal = procs.in_supported_terminal(surface, terminal)
            found[entry.session_id] = Session(
                session_id=entry.session_id,
                pid=entry.pid,
                cwd=entry.cwd,
                name=entry.name,
                account=claude.account_email(entry.config_dir),
                config_dir=entry.config_dir,
                repo=str(root) if root else None,
                terminal_id=surface if in_supported_terminal else None,
                in_supported_terminal=in_supported_terminal,
                started_at=entry.started_at or 0.0,
                remote_control=entry.remote_control,
                handed_over_by=procs.environ_var(entry.pid, "CC_TTY_HANDED_OVER_BY"),
            )
        for key in ambiguous:
            del found[key]
        for record in codex.live():
            if record.claude_pid is None:
                continue
            root = repos.repo_root(record.cwd)
            found[record.session_id] = Session(
                session_id=record.session_id,
                pid=record.claude_pid,
                cwd=record.cwd,
                name=codex.tab_name(record.claude_pid, record.session_id)
                or f"codex-{repos.name_for(Path(record.cwd))}",
                account=None,
                config_dir=record.config_dir,
                repo=str(root) if root else None,
                terminal_id=record.terminal_id,
                in_supported_terminal=True,
                started_at=record.started_at,
                agent="codex",
            )
    return sorted(found.values(), key=lambda s: (s.repo or s.cwd, s.name or ""))


def canonical_id(session_id: str) -> str:
    """The session of the tab, for a conversation Claude moved to the background: it
    then runs in a `bg` job under its own id, and the tab keeps its entry, whose
    `parkedJobId` names the job. The link is recorded for `restore`, which finds no
    entry left after a crash."""
    if session_id.startswith(agents.CODEX_PREFIX):
        return session_id
    with procs.snapshot():
        entries = claude.live_sessions(known_config_dirs())
    job = next(
        (e.job_id for e in entries if e.session_id == session_id and e.kind == "bg"),
        None,
    )
    if job is None:
        return session_id
    tab = next((e for e in entries if e.parked_job_id == job), None)
    if tab is None:
        return session_id
    with contextlib.suppress(OSError):
        registry.note_parked(tab.session_id, session_id)
    return tab.session_id


MIN_ID_PREFIX = 4


def find(query: str, candidates: list[Session] | None = None) -> list[Session]:
    """Sessions named `query`, else whose id is or starts with it."""
    pool = live() if candidates is None else candidates
    named = [s for s in pool if s.name == query]
    if named:
        return named
    exact = [s for s in pool if s.session_id == query]
    if exact or len(query) < MIN_ID_PREFIX:
        return exact
    return [s for s in pool if s.session_id.startswith(query)]


def address(session_id: str) -> str | None:
    """Where another Claude Code process reaches the live session `session_id`,
    whatever its config dir: the socket Claude Code listens on, named after its
    pid. Claude Code addresses a session by its id only within its own config dir."""
    found = next((s for s in live() if s.session_id == session_id), None)
    if found is None or found.agent != "claude":
        return None
    runtime = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    socket = Path(runtime) / "cc-socks" / f"{found.pid}.sock"
    return (
        f"uds:{socket}" if _own(socket) and _own(socket.parent, folder=True) else None
    )


def _own(path: Path, folder: bool = False) -> bool:
    """Whether `path` is the user's, a folder only they can write to: without
    `XDG_RUNTIME_DIR` the sockets are in the temporary directory, where another user
    could set one up first and receive the tasks sent to it."""
    try:
        found = path.lstat()
    except OSError:
        return False
    if found.st_uid != os.getuid():
        return False
    return not folder or (stat.S_ISDIR(found.st_mode) and not found.st_mode & 0o022)
