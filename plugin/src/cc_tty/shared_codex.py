"""View-only Codex conversations. Server processes outlive individual displays."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import UUID

from cc_tty import agents, procs, state

EXPIRY = 10
Row = dict[str, Any]


def index(home: Path) -> Path:
    scope = hashlib.sha256(str(home).encode()).hexdigest()
    return state.state_dir() / "codex" / "shared" / f"{scope}.json"


def _turn_path(home: Path, key: str) -> Path:
    # Never use a key from the presence file as a path component.
    digest = hashlib.sha256(key.encode()).hexdigest()
    return index(home).with_suffix("") / f"{digest}.json"


def _recent(data: Any, now: float) -> dict[str, Row]:
    if not isinstance(data, dict):
        return {}
    return {
        key: item
        for key, item in data.items()
        if isinstance(item, dict)
        and isinstance(item.get("seen"), (float, int))
        and now - EXPIRY < item["seen"] <= now
    }


def _update(path: Path, server: str, change: Callable[[Any], Any]) -> Any:
    """Recheck the parent under the lock for both hooks and display reads.

    A request queued before a daemon restart can acquire the lock after a
    replacement already wrote its state. An orphan cannot still have the
    original app server as its parent.
    """

    def guarded(data: Any) -> Any:
        if procs.codex_server() != server:
            return None
        return change(data)

    return state.update(path, guarded)


def activity(
    home: Path, key: str, turn: Any, value: str, new_turn: bool, server: str
) -> None:
    """A hook may precede the first read. Only reads grant visibility."""
    if not isinstance(turn, str) or not turn:
        return

    def change(data: Any) -> Any:
        now = time.time()
        item = data if isinstance(data, dict) else {}
        if item.get("server") != server:
            item = {"server": server}
        previous = item.get("turn")
        if previous == turn:
            if new_turn or item["state"] in ("", value):
                return None
        elif previous:
            # A delayed prompt hook must not reactivate a superseded turn.
            retired = item.get("retired", [])
            if not new_turn or turn in retired:
                return None
            item["retired"] = [*retired, previous]
        item.update(turn=turn, state=value, since=now)
        return item

    _update(_turn_path(home, key), server, change)


def presence(home: Path, thread: Row | None, server: str | None = None) -> list[Row]:
    """Refresh the displayed thread or just read peers for a local client."""
    path = index(home)
    if thread is not None and server:
        key = agents.reference("codex", str(UUID(thread["id"])))
        cwd = thread["workspace"]["cwd"]
        if not isinstance(cwd, str) or not cwd:
            return []
        name = Path(cwd).name or key[-8:]

        def change(data: Any) -> Any:
            now = time.time()
            rows = _recent(data, now)
            rows = {sid: r for sid, r in rows.items() if r.get("server") == server}
            rows[key] = {"name": f"[Codex] {name}", "seen": now, "server": server}
            return rows

        try:
            data = _update(path, server, change)
        except OSError:
            data = change(state.read_json(path))
    else:
        data = state.read_json(path)
    # Presence can expire during a long approval or laptop sleep. Only a
    # new turn or daemon can supersede activity, regardless of how long the gap was.
    peers = []
    for key, item in _recent(data, time.time()).items():
        current = state.read_json(_turn_path(home, key))
        turn = (
            current
            if isinstance(current, dict) and current.get("server") == item.get("server")
            else {}
        )
        peers.append(
            {
                "session": key,
                "name": item["name"],
                "state": turn.get("state", ""),
                "since": turn.get("since", 0),
                "queued": False,
            }
        )
    return peers
