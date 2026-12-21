"""View-only Codex conversations. Server processes outlive individual displays."""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, BinaryIO
from uuid import UUID

from cc_tty import agents, procs, repos, state

EXPIRY = 10
# A footer refreshes about once a second: past this, it shows something else.
REFRESHED = 4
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
    return _scope(home) / hashlib.sha256(server.encode()).hexdigest()


def _digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _turn_path(path: Path, key: str) -> Path:
    return path / f"{_digest(key)}.jsonl"


def _runs(server: object) -> bool:
    pid, _, start = server.partition(":") if isinstance(server, str) else ("", "", "")
    return pid.isdecimal() and bool(start) and procs.is_alive(int(pid), start)


def last_activity(key: str) -> Row | None:
    """The state the hooks of a daemon still running last recorded for a
    conversation, whichever tab shows it."""
    folder = state.state_dir() / "codex" / "shared"
    for path in folder.glob(f"*/*/{_digest(key)}.jsonl"):
        turn = _activity(path)
        if turn and _runs(turn.get("server")):
            return turn
    return None


def _displays(home: Path, server: str | None) -> Iterator[Row]:
    """What each footer last showed. Without `server`, those of the servers alive."""
    paths = (
        index(home, server).glob("*.json") if server else _scope(home).glob("*/*.json")
    )
    alive: dict[str, bool] = {}
    for path in paths:
        item = state.read_json(path)
        now = time.time()
        if not isinstance(item, dict):
            continue
        key, owner, seen = item.get("session"), item.get("server"), item.get("seen")
        if (
            not isinstance(key, str)
            or not isinstance(owner, str)
            or not isinstance(item.get("name"), str)
            or not isinstance(seen, (float, int))
            or seen > now
            or index(home, owner) != path.parent
        ):
            continue
        if not server:
            if owner not in alive:
                alive[owner] = _runs(owner)
            if not alive[owner]:
                continue
        yield item


def _recent(home: Path, server: str | None) -> dict[str, Row]:
    rows: dict[str, Row] = {}
    for item in _displays(home, server):
        key = item["session"]
        if item["seen"] > time.time() - EXPIRY and (
            key not in rows or item["name"] < rows[key]["name"]
        ):
            rows[key] = item
    return rows


def left(home: Path) -> dict[str, Row]:
    """The conversations a footer showed and no footer shows any more: their tab went
    to another one, as with a `/new`, or closed."""
    last: dict[str, Row] = {}
    for item in _displays(home, None):
        key = item["session"]
        if key not in last or item["seen"] > last[key]["seen"]:
            last[key] = item
    now = time.time()
    return {key: row for key, row in last.items() if now - row["seen"] >= REFRESHED}


def _apply(item: Row, event: Row) -> None:
    turn = event["turn"]
    previous = item.get("turn")
    if previous == turn:
        if (
            event["new_turn"]
            or not item["state"]
            or (item["state"] == event["state"] and item["state"] != "waiting")
        ):
            return
    elif previous:
        retired = item.setdefault("retired", set())
        if not event["new_turn"] or turn in retired:
            return
        retired.add(previous)
    item.update(
        turn=turn,
        state=event["state"],
        since=event["since"],
        order=event["order"],
        server=event.get("server"),
    )


@dataclass
class _Cursor:
    offset: int = 0
    latest: int = -1
    item: Row = field(default_factory=dict)


@lru_cache(maxsize=128)
def _cursor(path: Path, inode: int) -> _Cursor:
    """The provider processes requests serially. Only cache folded metadata."""
    return _Cursor()


def _events(stream: BinaryIO) -> list[Row]:
    events = []
    for line in stream:
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if (
            isinstance(event, dict)
            and isinstance(event.get("order"), int)
            and isinstance(event.get("turn"), str)
            and isinstance(event.get("new_turn"), bool)
            and isinstance(event.get("since"), (int, float))
            and event.get("state") in ("", "working", "waiting", "done")
        ):
            events.append(event)
    return events


def _activity(path: Path) -> Row:
    try:
        with path.open("rb") as stream:
            stat = os.fstat(stream.fileno())
            cursor = _cursor(path, stat.st_ino)
            stream.seek(cursor.offset)
            events = _events(stream)
            # A paused hook can append after a later event was already
            # displayed. Replay only on inversion or file truncation.
            if stat.st_size < cursor.offset or any(
                e["order"] < cursor.latest for e in events
            ):
                stream.seek(0)
                events = _events(stream)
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
    home: Path,
    key: str,
    turn: Any,
    value: str,
    new_turn: bool,
    server: str,
    received: int | None = None,
) -> None:
    """Assign order before I/O. Each hook appends one record in one write."""
    if not isinstance(turn, str) or not turn:
        return
    # Python 3.9 on macOS rebases monotonic_ns per process. Capture the
    # shared system clock before resolving the daemon or doing file I/O.
    if received is None:
        received = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
    # Within one clock tick, start before progress, then approval and
    # completion. An interruption wins a tie with completion.
    rank = 0 if new_turn else {"working": 1, "waiting": 2, "done": 3, "": 4}[value]
    event = {
        "order": received * 10 + rank,
        "turn": turn,
        "state": value,
        "since": time.time(),
        "new_turn": new_turn,
        "server": server,
    }
    path = _turn_path(index(home, server), key)
    with state.open_append(path) as output:
        # A leading separator isolates this event even if the previous
        # append ran out of disk space before its trailing newline.
        os.write(output.fileno(), ("\n" + json.dumps(event) + "\n").encode())


def presence(home: Path, thread: Row | None, server: str | None = None) -> list[Row]:
    """Refresh the displayed thread or just read peers for a local client."""
    if thread is not None and server:
        path = index(home, server)
        key = agents.reference("codex", str(UUID(thread["id"])))
        cwd = thread["workspace"]["cwd"]
        if not isinstance(cwd, str) or not cwd:
            return []
        name = repos.name_for(cwd) or key[-8:]

        # One file per provider and thread. A paused read cannot replace
        # another display's refresh, even after the state lock times out.
        target = _turn_path(path, key).with_suffix(f".{os.getpid()}.json")

        def change(_data: Any) -> Row:
            now = time.time()
            return {
                "session": key,
                "name": name,
                "seen": now,
                "server": server,
            }

        try:
            current = state.update(target, change)
        except OSError:
            current = change(None)
        rows = _recent(home, server)
        rows.setdefault(key, current)
    else:
        rows = _recent(home, None)
    peers = []
    # Refresh and expiry belong to displays. Thread IDs remain stable when
    # another display takes over, so neighbours and dots stay in place.
    for key, item in sorted(rows.items()):
        path = _turn_path(index(home, item["server"]), key)
        turn = _activity(path)
        peers.append(
            {
                "session": key,
                "name": item["name"],
                "state": turn.get("state", ""),
                "since": turn.get("since", 0),
                "order": turn.get("order"),
                "queued": False,
            }
        )
    return peers
