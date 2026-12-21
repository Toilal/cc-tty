"""Running interactive sessions on this machine, across config dirs, with their tab."""

from __future__ import annotations

import contextlib
import os
import stat
import tempfile
from dataclasses import InitVar, dataclass
from pathlib import Path

from cc_tty import agents, claude, codex_tabs, codex_title, procs, registry, repos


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
    launch_id: InitVar[str | None] = None
    of_daemon: InitVar[bool] = False
    shows: InitVar[codex_title.Title | None] = None

    def __post_init__(
        self,
        launch_id: str | None,
        of_daemon: bool,
        shows: codex_title.Title | None,
    ) -> None:
        # Private and transient, never included in ps or route output.
        self.launch = launch_id
        self.shared = of_daemon
        self.title = shows


def known_config_dirs() -> list[str | None]:
    dirs: list[str | None] = [None, *claude.extra_config_dirs()]
    dirs += registry.config_dirs()
    return list(dict.fromkeys(dirs))


def live(*, selected_pid: int | None = None) -> list[Session]:
    """Interactive Claude Code and Codex sessions."""
    with procs.snapshot():
        entries = claude.live_sessions(known_config_dirs())
        found: dict[str, Session] = {}
        # Within the snapshot: off Linux it tells each process's start, by which
        # its environment is kept from one call to the next.
        for entry in entries:
            # Filter before deduplication so reordering two owners of
            # the same conversation cannot displace the selected process.
            if (
                (selected_pid is not None and entry.pid != selected_pid)
                or entry.session_id.startswith(agents.CODEX_PREFIX)
                or entry.kind not in (None, "interactive")
                or entry.session_id in found
            ):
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
        named = [e.name for e in entries if e.kind in (None, "interactive")]
        for tab in codex_tabs.tabs(named):
            if selected_pid is not None and tab.pid != selected_pid:
                continue
            root = repos.repo_root(tab.cwd)
            found[tab.session_id] = Session(
                session_id=tab.session_id,
                pid=tab.pid,
                cwd=tab.cwd,
                name=tab.name,
                account=None,
                config_dir=str(tab.home),
                repo=str(root) if root else None,
                terminal_id=tab.terminal_id,
                in_supported_terminal=True,
                started_at=tab.started_at,
                agent="codex",
                launch_id=tab.launch,
                of_daemon=tab.shared,
                shows=tab.title,
            )
    return sorted(found.values(), key=lambda s: (s.repo or s.cwd, s.name or ""))


def codex_caller(candidates: list[Session] | None = None) -> Session | None:
    """The displayed thread identifies the client even under a shared server."""
    thread = os.getenv("CODEX_THREAD_ID")
    if not thread:
        return None
    key = agents.CODEX_PREFIX + thread
    pool = live() if candidates is None else candidates
    return next((s for s in pool if s.session_id == key and s.agent == "codex"), None)


def caller(candidates: list[Session]) -> Session | None:
    """The session this command runs in, whichever its agent."""
    if found := codex_caller(candidates):
        return found
    tui = procs.codex_tui()
    pid = tui[0] if tui else procs.find_claude_pid()
    return next((s for s in candidates if s.pid == pid), None) if pid else None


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
