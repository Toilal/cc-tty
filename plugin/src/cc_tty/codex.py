"""Codex command hooks and the current conversation of each local TUI."""

from __future__ import annotations

import os
import time
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from cc_tty import agents, attention, procs, registry, runs, state


def home() -> Path:
    return (
        Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        .expanduser()
        .resolve()
    )


def rollout(home: Path, thread: str, everywhere: bool = False) -> Path | None:
    """The file of a conversation, there once it took a turn or a name: in the folder
    of the day it started, which its id (UUIDv7) tells, else `everywhere`."""
    days = ["*/*/*"] if everywhere else []
    with suppress(ValueError, OverflowError, OSError):
        started = datetime.fromtimestamp((UUID(thread).int >> 80) / 1000)
        days.insert(0, f"{started:%Y/%m/%d}")
    for day in days:
        for suffix in ("jsonl", "jsonl.zst"):
            found = (home / "sessions").glob(f"{day}/rollout-*-{thread}.{suffix}")
            if path := next(found, None):
                return path
    return None


def _index() -> Path:
    return registry.state_dir() / "codex" / "live.json"


def _live(entries: object) -> list[registry.SessionRecord]:
    """The index keeps one snapshot per process, including older owners of
    a thread resumed elsewhere. The registry has one record per thread."""
    if not isinstance(entries, list):
        return []
    found = []
    for data in entries:
        if not isinstance(data, dict) or data.get("agent") != "codex":
            continue
        key = data.get("session_id")
        if not state.is_id(key):
            continue
        record = registry.SessionRecord.from_data(data, Path(f"{key}.json"))
        if record and record.proc_start and record.running:
            found.append(record)
    return found


def live() -> list[registry.SessionRecord]:
    """Keep live threads out of crash restore even with ambiguous ownership."""
    from cc_tty import bindings

    active = _live(state.read_json(_index()))
    # Existing local tracking selects the last attached live owner.
    return [*{r.session_id: r for r in active}.values(), *bindings.live()]


def selectable() -> list[registry.SessionRecord]:
    """Never infer which shared client a duplicate thread belongs to."""
    from collections import Counter

    records = live()
    counts = Counter(r.session_id for r in records)
    return [record for record in records if counts[record.session_id] == 1]


def _seen(record: registry.SessionRecord) -> registry.SessionRecord:
    """The hooks' copy of a record, with what a look at its tab found since."""
    known = registry.get(record.session_id)
    if known and (known.claude_pid, known.proc_start) == (
        record.claude_pid,
        record.proc_start,
    ):
        record.name = known.name
        record.transcript_path = record.transcript_path or known.transcript_path
    return record


def _retire(
    record: registry.SessionRecord, reason: str, remaining: list[registry.SessionRecord]
) -> None:
    attention.forget(record.session_id, record.claude_pid)
    for other in reversed(remaining):
        if other.session_id == record.session_id:
            _seen(other).save()
            return
    record.ended_at = time.time()
    record.end_reason = reason
    _seen(record).save()


_ACTIVITY = {
    "UserPromptSubmit": attention.WORKING,
    "PermissionRequest": attention.WAITING,
    "PostToolUse": attention.WORKING,
    "Stop": attention.DONE,
    "Interrupt": "",
}


def _activity(
    key: str, pid: int, start: str, event: str, turn: object, selected: bool
) -> None:
    from cc_tty.waiting import roster, watcher

    if not isinstance(turn, str) or not turn:
        return
    if (
        attention.codex_event(
            key,
            pid,
            start,
            turn,
            _ACTIVITY[event],
            new_turn=event == "UserPromptSubmit",
        )
        and selected
    ):
        roster.note_state(key, _ACTIVITY[event])
        watcher.ensure_watching()


def _watch() -> None:
    from cc_tty.waiting import watcher

    watcher.watch_codex()


def record(payload: dict[str, Any], received: int | None = None) -> None:
    if received is None:
        received = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
    event = payload.get("hook_event_name")
    if payload.get("agent_id") or (
        event not in {"SessionStart", "SessionEnd"} and event not in _ACTIVITY
    ):
        return
    if event == "SessionStart" and (
        not isinstance(payload.get("cwd"), str)
        or not payload["cwd"]
        or any(
            payload.get(k) is not None and not isinstance(payload[k], str)
            for k in ("source", "transcript_path")
        )
    ):
        return
    if event in _ACTIVITY and (server := procs.codex_server()):
        from cc_tty import shared_codex

        key = agents.reference("codex", str(UUID(payload["session_id"])))
        shared_codex.activity(
            home(),
            key,
            payload.get("turn_id"),
            _ACTIVITY[event],
            event == "UserPromptSubmit",
            server,
            received,
        )
        # Codex waits for its hooks, and tools end many times a turn.
        if event != "PostToolUse":
            _watch()
        return
    if event == "SessionStart" and procs.codex_server():
        _watch()
        return
    surface, terminal = os.getenv("GHOSTTY_SURFACE_ID"), os.getenv("TERM_PROGRAM")
    if not procs.in_supported_terminal(surface, terminal):
        return
    process = procs.codex_tui()
    if not process:
        return
    pid, start = process
    key = agents.reference("codex", str(UUID(payload["session_id"])))

    def change(keys: object) -> list[dict[str, Any]] | None:
        active = _live(keys)
        # Serialize activity with session switches. Only the selectable
        # owner of a thread can change the state shown for its tab.
        owner_pid = next(
            (r.claude_pid for r in reversed(active) if r.session_id == key), None
        )
        current = next((r for r in active if r.claude_pid == pid), None)
        if event in _ACTIVITY:
            if current and current.session_id == key:
                _activity(
                    key, pid, start, event, payload.get("turn_id"), owner_pid == pid
                )
            return None
        remaining = [r for r in active if r is not current]
        if event == "SessionEnd":
            # A late end for the old thread cannot close its replacement.
            if not current or current.session_id != key:
                return None
            _retire(current, registry.CLOSED, remaining)
            return [state.as_data(r) for r in remaining]

        owner = procs.terminal_of(pid)
        session = registry.SessionRecord(
            session_id=key,
            agent="codex",
            cwd=payload["cwd"],
            transcript_path=payload.get("transcript_path"),
            config_dir=str(home()),
            claude_pid=pid,
            proc_start=start,
            terminal_id=surface,
            terminal=terminal,
            terminal_pid=owner[0] if owner else None,
            terminal_start=owner[1] if owner else None,
            start_source=payload.get("source"),
            shared=False,
        )
        if current and current.session_id == key:
            session.started_at = current.started_at
            session.transcript_path = session.transcript_path or current.transcript_path
        # A manual resume may replace the only evidence for an old layout
        # key. Preserve the association before replacing its terminal metadata.
        previous = registry.get(key)
        if previous and (
            previous.terminal_id,
            previous.terminal_pid,
            previous.terminal_start,
            previous.started_at,
        ) != (
            session.terminal_id,
            session.terminal_pid,
            session.terminal_start,
            session.started_at,
        ):
            for tab in runs.all_records():
                if not tab.session_id and runs.codex_overlap(tab, previous):
                    runs.bind_command(
                        tab, key if runs.hosted_codex(tab, previous) else None
                    )
        if not _seen(session).save():
            return None
        if not current or current.session_id != key:
            attention.forget(key, pid)
        if current and current.session_id != key:
            _retire(current, "resume", remaining)
        if run_id := os.getenv(runs.RUN_ID_ENV):
            run = runs.get(run_id)
            if (
                run
                and run.kind in ("codex", "command")
                # A launcher may already have recorded its signal while
                # the child still runs the first hook. Verify ancestry.
                and run.tab_open
                and run.terminal_id == surface
                and run.pid in procs.tab_processes(pid)
            ):
                if run.kind == "command":
                    runs.bind_command(run, key)
                else:
                    runs.follow(run_id, key, session.config_dir, prompt_taken=True)
        return [state.as_data(r) for r in [*remaining, session]]

    with procs.snapshot():
        state.update(_index(), change)
    if event == "SessionStart":
        _watch()


def owns(pid: int, key: str) -> bool:
    return any(
        record.claude_pid == pid and record.session_id == key for record in selectable()
    )
