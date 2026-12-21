"""The turns of the conversations the daemon runs for open tabs: whether one is at
work, and starting one with a task."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any

from cc_tty import agents, attention, codex_daemon, shared_codex
from cc_tty.sessions import Session

READ_SECONDS = 1.0
START_SECONDS = 10.0


def _thread(session: Session) -> str | None:
    """The conversation of a tab of the daemon, None when it is not known."""
    if not session.shared or session.session_id.startswith(agents.CODEX_TAB_PREFIX):
        return None
    return agents.native_id("codex", session.session_id)


def _read(daemon: codex_daemon.Daemon, thread: str) -> dict[str, Any]:
    found = daemon.request("thread/read", threadId=thread).get("thread")
    status = found.get("status") if isinstance(found, dict) else None
    return status if isinstance(status, dict) else {}


def _status(daemon: codex_daemon.Daemon, thread: str) -> str | None:
    kind = _read(daemon, thread).get("type")
    return kind if isinstance(kind, str) else None


def asks(session: Session) -> bool | None:
    """Whether the conversation waits for an answer of its user, None when it cannot
    be told."""
    thread = _thread(session)
    if thread is None or not session.config_dir or _left(session):
        return None
    home = Path(session.config_dir)
    with suppress(OSError), codex_daemon.Daemon(home, READ_SECONDS) as daemon:
        status = _read(daemon, thread)
        if status.get("type"):
            return bool(status.get("activeFlags"))
    return None


def at_work(session: Session) -> bool | None:
    """Whether a turn is at work in the session, None when it cannot be told."""
    thread = _thread(session)
    if thread is None or not session.config_dir or _left(session):
        return None
    home = Path(session.config_dir)
    with suppress(OSError), codex_daemon.Daemon(home, READ_SECONDS) as daemon:
        if status := _status(daemon, thread):
            return status == "active"
    found = attention.recorded(session.session_id, session.pid)
    if found is None or not found.state:
        return None
    return found.state in (attention.WORKING, attention.WAITING)


def reachable(candidates: list[Session]) -> set[str]:
    """The sessions, among `candidates`, that can take a task now."""
    found: set[str] = set()
    for home in {s.config_dir for s in candidates if s.config_dir and _thread(s)}:
        here = [s for s in candidates if s.config_dir == home]
        with suppress(OSError):
            found.update(_idle(Path(home), here))
    return found


def _left(session: Session) -> bool:
    """Whether the tab shows another conversation, after a `/new`, than the one it
    still goes by, where a task would be worked on unseen."""
    if not session.config_dir:
        return False
    row = shared_codex.left(Path(session.config_dir)).get(session.session_id)
    # Another tab may have shown it before this one opened.
    return row is not None and row["seen"] >= session.started_at


def _idle(home: Path, candidates: list[Session]) -> Iterator[str]:
    with codex_daemon.Daemon(home, READ_SECONDS) as daemon:
        for session in candidates:
            thread = _thread(session)
            if thread and not _left(session):
                with suppress(codex_daemon.Refused):
                    if _status(daemon, thread) == "idle":
                        yield session.session_id


def start(session: Session, task: str) -> str:
    """Start a turn on `task` in the conversation the session shows: the id of the
    turn, once the daemon has started it. Raises `OSError` otherwise."""
    if (thread := _thread(session)) is None or not session.config_dir:
        raise codex_daemon.Unavailable("no daemon runs its conversation")
    home = Path(session.config_dir)
    if _left(session):
        raise codex_daemon.Unavailable("its tab shows another conversation")
    with codex_daemon.Daemon(home, START_SECONDS) as daemon:
        status = _status(daemon, thread)
        if status != "idle":
            why = "a turn is at work in it" if status == "active" else "it is not open"
            raise codex_daemon.Unavailable(why)
        said = [{"type": "text", "text": task}]
        try:
            answer = daemon.request("turn/start", threadId=thread, input=said)
        except codex_daemon.Refused:
            raise
        except OSError as error:
            why = "the Codex daemon did not confirm the task: it may be at work on it"
            raise codex_daemon.Unavailable(why) from error
        turn = answer.get("turn")
        if not isinstance(turn, dict) or not isinstance(turn.get("id"), str):
            raise codex_daemon.Unavailable("the Codex daemon told of no turn")
        return str(turn["id"])
