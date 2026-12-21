"""The one list of tab names, shared by the sessions of both agents."""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from itertools import count
from pathlib import Path
from typing import Any

from cc_tty import agents, locks, procs, registry, runs, state

# How long a name given to a Claude session is held for it: until its `/rename`
# shows in Claude Code's own list.
RENAME_SECONDS = 90.0


class _Held(threading.local):
    depth = 0


_held = _Held()


@contextmanager
def allocation_lock() -> Iterator[None]:
    """Held from reading the names taken to recording the one given. Listing the
    sessions names the Codex tabs met for the first time: a caller holding the
    lock lists them too."""
    if _held.depth:
        yield
        return
    with locks.exclusive(registry.state_dir() / "allocation.lock", 15):
        _held.depth += 1
        try:
            yield
        finally:
            _held.depth -= 1


@contextmanager
def claim_lock() -> Iterator[None]:
    """Only for the final expiry check and publishing or observing a PID."""
    with locks.exclusive(registry.state_dir() / "claim.lock", 15):
        yield


def _path() -> Path:
    return registry.state_dir() / "names.json"


def _entries(data: object) -> list[dict[str, Any]]:
    """The names given to processes still running."""
    if not isinstance(data, list):
        return []
    now = time.time()
    return [
        entry
        for entry in data
        if isinstance(entry, dict)
        and isinstance(entry.get("pid"), int)
        and isinstance(entry.get("start"), str)
        and isinstance(entry.get("name"), str)
        and isinstance(entry.get("at"), (int, float))
        and (entry.get("agent") == "codex" or now - entry["at"] < RENAME_SECONDS)
        and procs.is_alive(entry["pid"], entry["start"])
    ]


def given() -> list[dict[str, Any]]:
    return _entries(state.read_json(_path()))


def ended() -> list[dict[str, Any]]:
    """The Codex tabs with a session record whose process is gone, until `forget`."""
    return _ended(state.read_json(_path()))


def _ended(data: object) -> list[dict[str, Any]]:
    return [
        entry
        for entry in (data if isinstance(data, list) else [])
        if isinstance(entry, dict)
        and isinstance(entry.get("recorded"), str)
        and isinstance(entry.get("pid"), int)
        and isinstance(entry.get("start"), str)
        and not procs.is_alive(entry["pid"], entry["start"])
    ]


def record(
    entries: list[dict[str, Any]], forget: Iterable[dict[str, Any]] = ()
) -> None:
    """Keep `entries`, each in place of its process's, and those `ended` until the
    look that noted their end has them forgotten."""
    changed = {(entry["pid"], entry["start"]) for entry in (*entries, *forget)}

    def change(data: object) -> list[dict[str, Any]]:
        before = [*_entries(data), *_ended(data)]
        kept = [e for e in before if (e["pid"], e["start"]) not in changed]
        return [*kept, *entries]

    state.update(_path(), change)


def reserve(agent: agents.Agent, pid: int, name: str) -> None:
    start = procs.proc_start(pid)
    if start:
        record(
            [
                {
                    "agent": agent,
                    "pid": pid,
                    "start": start,
                    "name": name,
                    "at": time.time(),
                }
            ]
        )


def taken(live: Iterable[str | None], but: int | None = None) -> set[str]:
    """The names of the `live` sessions, those given to processes (`but` one's own
    left out) or read as a Codex conversation's title, and those of the tabs being
    opened, then for their launcher's lifetime."""
    names: list[str | None] = [*live]
    for entry in given():
        if entry["pid"] != but:
            names += [entry["name"], entry.get("title")]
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
    return {name for name in names if name}


def unique(base: str, taken: Iterable[str | None]) -> str:
    """`base`, or `base2`, `base3`… when a running session already has that name."""
    names = set(taken)
    if base not in names:
        return base
    return next(f"{base}{n}" for n in count(2) if f"{base}{n}" not in names)


def stem(name: str, base: str) -> str | None:
    """`name` without its number, when it is one given from `base`: `api`, `api2`,
    `web > api`."""
    match = re.fullmatch(rf"((?:.+ > )?{re.escape(base)})(?:[2-9]|[1-9]\d+)?", name)
    return match[1] if match else None
