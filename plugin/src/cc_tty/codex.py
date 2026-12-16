"""Codex command hooks and the current conversation of each local TUI."""

from __future__ import annotations

import os
import time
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


def _index() -> Path:
    return registry.state_dir() / "codex" / "live.json"


def _live(keys: object) -> list[registry.SessionRecord]:
    if not isinstance(keys, list):
        return []
    return [
        record
        for key in keys
        if isinstance(key, str)
        and key.startswith(agents.CODEX_PREFIX)
        and (record := registry.get(key)) is not None
        and record.proc_start
        and record.running
    ]


def live() -> list[registry.SessionRecord]:
    """Bound polling cost by the active TUIs, even with long registry histories."""
    return _live(state.read_json(_index()))


def _retire(record: registry.SessionRecord, reason: str) -> None:
    record.ended_at = time.time()
    record.end_reason = reason
    record.save()
    attention.forget(record.session_id)


def record(payload: dict[str, Any]) -> None:
    event = payload.get("hook_event_name")
    if event not in {"SessionStart", "SessionEnd"} or payload.get("agent_id"):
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
    surface, terminal = os.getenv("GHOSTTY_SURFACE_ID"), os.getenv("TERM_PROGRAM")
    if not procs.in_supported_terminal(surface, terminal):
        return
    process = procs.codex_tui()
    if not process:
        return
    pid, start = process
    key = agents.reference("codex", str(UUID(payload["session_id"])))

    def change(keys: object) -> list[str] | None:
        active = _live(keys)
        current = next((r for r in active if r.claude_pid == pid), None)
        if event == "SessionEnd":
            # A late end for the old thread cannot close its replacement.
            if not current or current.session_id != key:
                return None
            _retire(current, registry.CLOSED)
            return [r.session_id for r in active if r is not current]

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
        )
        if current and current.session_id == key:
            session.started_at = current.started_at
            session.transcript_path = session.transcript_path or current.transcript_path
        if not session.save():
            return None
        if current and current.session_id != key:
            _retire(current, "resume")
        if run_id := os.getenv(runs.RUN_ID_ENV):
            run = runs.get(run_id)
            if (
                run
                and run.kind == "codex"
                and run.running
                and run.terminal_id == surface
                and run.pid in procs.tab_processes(pid)
            ):
                runs.follow(run_id, key, session.config_dir, prompt_taken=True)
        return [
            r.session_id for r in active if r is not current and r.session_id != key
        ] + [key]

    with procs.snapshot():
        state.update(_index(), change)


def tab_name(pid: int, key: str) -> str | None:
    run_id = procs.environ_var(pid, runs.RUN_ID_ENV)
    run = runs.get(run_id) if run_id else None
    if run and run.kind == "codex" and run.session_id == key and run.running:
        return run.name
    return None


def owns(pid: int, key: str) -> bool:
    return any(
        record.claude_pid == pid and record.session_id == key for record in live()
    )
