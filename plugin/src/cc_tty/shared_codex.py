"""View-only Codex conversations. Server processes outlive individual displays."""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache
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
    return path.with_suffix("") / f"{digest}.jsonl"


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
        retired = item.setdefault("retired", set())
        if not event["new_turn"] or turn in retired:
            return
        retired.add(previous)
    item.update(turn=turn, state=event["state"], since=event["since"])


@dataclass
class _Cursor:
    offset: int = 0
    latest: int = -1
    item: Row = field(default_factory=dict)


@lru_cache(maxsize=128)
def _cursor(path: Path, inode: int) -> _Cursor:
    """The provider processes requests serially. Only cache folded metadata."""
    return _Cursor()


def _activity(path: Path) -> Row:
    try:
        with path.open("rb") as stream:
            stat = os.fstat(stream.fileno())
            cursor = _cursor(path, stat.st_ino)
            stream.seek(cursor.offset)
            events = [json.loads(line) for line in stream]
            # A paused hook can append after a later event was already
            # displayed. Replay only on inversion or file truncation.
            if stat.st_size < cursor.offset or any(
                e["order"] < cursor.latest for e in events
            ):
                stream.seek(0)
                events = [json.loads(line) for line in stream]
                cursor.item = {}
                cursor.latest = -1
            for event in sorted(events, key=lambda e: e["order"]):
                _apply(cursor.item, event)
                cursor.latest = event["order"]
            cursor.offset = stream.tell()
            return cursor.item
    except (OSError, ValueError, TypeError, KeyError):
        return {}


def activity(
    home: Path, key: str, turn: Any, value: str, new_turn: bool, server: str
) -> None:
    """Assign order before I/O. Each hook appends one record in one write."""
    if not isinstance(turn, str) or not turn:
        return
    event = {
        "order": time.monotonic_ns(),
        "turn": turn,
        "state": value,
        "since": time.time(),
        "new_turn": new_turn,
    }
    path = _turn_path(index(home, server), key)
    with state.open_append(path) as output:
        os.write(output.fileno(), (json.dumps(event) + "\n").encode())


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
        turn = _activity(path)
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
