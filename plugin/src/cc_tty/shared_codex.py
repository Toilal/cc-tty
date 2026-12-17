"""View-only Codex conversations. Server processes outlive individual displays."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any
from uuid import UUID

from cc_tty import agents, locks, procs, state

EXPIRY = 10
Row = dict[str, Any]


def _scope(home: Path) -> Path:
    return (
        state.state_dir()
        / "codex"
        / "shared"
        / hashlib.sha256(str(home).encode()).hexdigest()
    )


def index(home: Path, server: str) -> Path:
    # Each lifetime has separate files, even if a writer from the previous
    # daemon is paused just before the atomic replacement.
    return _scope(home) / (hashlib.sha256(server.encode()).hexdigest() + ".json")


def _turn_path(path: Path, key: str) -> Path:
    digest = hashlib.sha256(key.encode()).hexdigest()
    return path.with_suffix("") / f"{digest}.json"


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


def _local_peers(home: Path) -> dict[str, Row]:
    """A local client can also display threads from a live shared server."""
    peers = {}
    for path in _scope(home).glob("*.json"):
        rows = _recent(state.read_json(path), time.time())
        if not rows:
            continue
        server = next(iter(rows.values())).get("server")
        if not isinstance(server, str) or index(home, server) != path:
            continue
        pid, _, start = server.partition(":")
        if pid.isdecimal() and start and procs.is_alive(int(pid), start):
            peers.update(rows)
    return peers


def _update(path: Path, change: Callable[[Any], Any]) -> Any:
    # The general state lock degrades to unlocked writes under contention.
    # Require serialization for this file, even when a provider stalls.
    state.make_dir(path.parent)
    with locks.exclusive(path.with_suffix(".lock"), state.LOCK_SECONDS):
        return state.update(path, change)


def _apply(item: Row, event: Row) -> None:
    turn = event["turn"]
    previous = item.get("turn")
    if previous == turn:
        if event["new_turn"] or item["state"] in ("", event["state"]):
            return
    elif previous:
        retired = item.get("retired", [])
        if not event["new_turn"] or turn in retired:
            return
        item["retired"] = [*retired, previous]
    item.update(turn=turn, state=event["state"], since=event["since"])


def _fold(data: Any, pending: list[Path]) -> Row:
    item = data if isinstance(data, dict) else {}
    for entry in pending:
        if entry.name <= item.get("processed", ""):
            continue
        event = state.read_json(entry)
        if isinstance(event, dict):
            _apply(item, event)
            item["processed"] = entry.name
    return item


def activity(
    home: Path, key: str, turn: Any, value: str, new_turn: bool, server: str
) -> None:
    """A hook may precede the first read. Only reads grant visibility."""
    if not isinstance(turn, str) or not turn:
        return
    path = _turn_path(index(home, server), key)
    event = {"turn": turn, "state": value, "since": time.time(), "new_turn": new_turn}
    pending: list[Path] = []

    def change(data: Any) -> Any:
        pending.extend(sorted(path.with_suffix(".pending").glob("*.json")))
        item = _fold(data, pending)
        _apply(item, event)
        return item

    try:
        _update(path, change)
    except locks.Held:
        # Never lose a one-shot approval when a stalled writer outlasts the
        # hook deadline. Readers can apply it until the next hook folds it in.
        entry = path.with_suffix(".pending") / f"{time.monotonic_ns():020}.json"
        state.write_json(entry, event)
        return
    for entry in pending:
        with suppress(OSError):
            entry.unlink()


def presence(home: Path, thread: Row | None, server: str | None = None) -> list[Row]:
    """Refresh the displayed thread or just read peers for a local client."""
    if thread is not None and server:
        path = index(home, server)
        key = agents.reference("codex", str(UUID(thread["id"])))
        cwd = thread["workspace"]["cwd"]
        if not isinstance(cwd, str) or not cwd:
            return []
        name = Path(cwd).name or key[-8:]

        def change(data: Any) -> Any:
            now = time.time()
            rows = _recent(data, now)
            rows[key] = {"name": f"[Codex] {name}", "seen": now, "server": server}
            return rows

        try:
            data = _update(path, change)
        except OSError:
            data = change(state.read_json(path))
    else:
        data = _local_peers(home)
    # Presence can expire during a long approval or laptop sleep. Only a
    # new turn or daemon can supersede activity, regardless of how long the gap was.
    peers = []
    for key, item in _recent(data, time.time()).items():
        path = _turn_path(index(home, item["server"]), key)
        pending = sorted(path.with_suffix(".pending").glob("*.json"))
        turn = _fold(state.read_json(path), pending)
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
