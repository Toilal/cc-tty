"""Sessions recorded by the plugin's SessionStart / SessionEnd hooks.

Claude Code deletes its own `<config>/sessions/<pid>.json` entry when it is killed,
so the plugin keeps an independent record that survives the process.
"""

from __future__ import annotations

import functools
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from cc_tty import __version__, agents, claude, procs, state

# The one SessionEnd reason that leaves a session restorable: "other" covers signals
# (SIGHUP, SIGTERM), until Ghostty turns out to have outlived it
# (`settle_closed_tabs`). Under any other reason its user chose to leave: `clear`,
# `resume`, `logout`, `prompt_input_exit`, one a later Claude Code adds, and
# cc-tty's own, for `cc-tty close` and a tab or window closed in Ghostty.
SIGNALLED = "other"
CLOSED = "closed"
TAB_CLOSED = "tab-closed"
# Restorable on request (`--closed`): the session left with its tab, not for another
# conversation in it (`clear`, `resume`). Closing a tab can end it as
# `prompt_input_exit`, the reason of `/exit` and Ctrl+D.
CLOSED_END_REASONS = frozenset({CLOSED, TAB_CLOSED, "prompt_input_exit", "logout"})
# Ghostty must outlive a signalled end by this much for it to count as a closed tab: a
# shutdown signals Claude and Ghostty at about the same time.
SETTLE_DELAY_SECONDS = 10.0
# Claude Code passes the plugin's `userConfig` values to hooks only, as
# CLAUDE_PLUGIN_OPTION_<KEY>: the hooks record them for the session's other processes.
PLUGIN_OPTION_PREFIX = "CLAUDE_PLUGIN_OPTION_"


state_dir = state.state_dir


def sessions_dir() -> Path:
    return state_dir() / "sessions"


def _path(session_id: str) -> Path:
    return state.record_path(sessions_dir(), session_id)


@dataclass
class SessionRecord:
    session_id: str
    cwd: str
    transcript_path: str | None = None
    config_dir: str | None = None
    claude_pid: int | None = None
    proc_start: str | None = None
    terminal_id: str | None = None
    terminal: str | None = None
    terminal_pid: int | None = None
    terminal_start: str | None = None
    started_at: float = field(default_factory=time.time)
    ended_at: float | None = None
    end_reason: str | None = None
    plugin_options: dict[str, str] = field(default_factory=dict)
    plugin_version: str | None = None
    # The session of the background job Claude moved this conversation to, the tab
    # left showing it.
    parked_into: str | None = None
    # When its process went, for one found gone with no end recorded.
    lost_at: float | None = None
    # The SessionStart `source`: `startup` for a new conversation, `resume`…
    start_source: str | None = None
    other: dict[str, Any] = field(default_factory=dict, repr=False)

    agent: agents.Agent = "claude"
    # Preserve the observation even when Ghostty exits later.
    ambiguous_exit: bool = False
    # What a look at a Codex tab found: its name, and whether Codex's shared daemon
    # runs its conversation. None: recorded by a version that did not look.
    name: str | None = None
    shared: bool | None = None

    @property
    def unidentified(self) -> bool:
        """A Codex tab whose conversation was never known."""
        return self.session_id.startswith(agents.CODEX_TAB_PREFIX)

    @property
    def looked_at(self) -> bool:
        return self.agent == "codex" and self.shared is not None

    @property
    def running(self) -> bool:
        return (
            self.ended_at is None
            and self.claude_pid is not None
            and procs.is_alive(self.claude_pid, self.proc_start)
        )

    @property
    def deliberately_ended(self) -> bool:
        return self.end_reason not in (None, SIGNALLED)

    @property
    def gone_at(self) -> float | None:
        """When it ended, as recorded: by its end hook, else once found gone."""
        return self.ended_at or self.lost_at

    def save(self) -> bool:
        agents.native_id(self.agent, self.session_id)

        def replace(current: SessionRecord | None) -> SessionRecord:
            if current is not None:
                self.other = {**current.other, **self.other}
            return self

        return _update(self.session_id, replace) is not None

    @classmethod
    def load(cls, path: Path) -> SessionRecord | None:
        return cls.from_data(state.read_json(path), path)

    @classmethod
    def from_data(cls, data: Any, path: Path) -> SessionRecord | None:
        if data is None:
            return None
        if not isinstance(data, dict):
            state.rejected(path, "not an object")
            return None
        try:
            record = cls(**state.record_arguments(cls, data))
            agents.native_id(record.agent, record.session_id)
            if path.stem != record.session_id:
                raise ValueError("session id does not match file name")
        except (TypeError, ValueError) as error:
            state.rejected(path, str(error))
            return None
        return record


def get(session_id: str) -> SessionRecord | None:
    if not state.is_id(session_id):
        return None
    return SessionRecord.load(_path(session_id))


def allows_claude_fallback(session_id: str) -> bool:
    """A missing hook permits fallback. A rejected record must stay rejected."""
    if not state.is_id(session_id) or session_id.startswith(agents.CODEX_PREFIX):
        return False
    return not _path(session_id).exists() or get(session_id) is not None


def _update(
    session_id: str,
    change: Callable[[SessionRecord | None], SessionRecord | None],
) -> SessionRecord | None:
    """Apply `change` to the session's record as it is on disk, under its lock, and
    save what it returns (None: nothing to save). The record afterwards."""
    path = _path(session_id)
    after: list[SessionRecord | None] = [None]

    def apply(data: Any) -> Any:
        record = SessionRecord.from_data(data, path)
        # A rejected record still belongs to its writer. Only a missing one
        # can be created by a hook or by closing an unrecorded session.
        if record is None and data is not None:
            return None
        changed = change(record)
        after[0] = changed or record
        return None if changed is None else state.as_data(changed)

    state.update(path, apply, indent=2)
    return after[0]


def note_parked(tab_session: str, job_session: str) -> None:
    def park(record: SessionRecord | None) -> SessionRecord | None:
        if record is None or record.parked_into == job_session:
            return None
        record.parked_into = job_session
        return record

    _update(tab_session, park)


def note_lost(session_id: str, lost_at: float | None) -> None:
    """When the session, found gone with no end recorded, went; None for one that
    turns out to run."""

    def lose(record: SessionRecord | None) -> SessionRecord | None:
        if record is None or record.ended_at is not None:
            return None
        if (record.lost_at is None) == (lost_at is None):
            return None
        if record.agent == "codex":
            identified = record.terminal_pid and record.terminal_start
            outlived = _outlived_now(record)
            record.ambiguous_exit = lost_at is not None and (
                not identified or (outlived and not record.looked_at)
            )
            if lost_at is not None and outlived and record.looked_at:
                # Its terminal has yet to outlive it, from now on.
                record.lost_at = time.time()
                return record
        record.lost_at = lost_at
        return record

    _update(session_id, lose)


def _outlived_now(record: SessionRecord) -> bool:
    """Whether its terminal runs, asked anew: the watcher outlives terminals."""
    return bool(
        record.terminal_pid
        and record.terminal_start
        and procs.is_alive(record.terminal_pid, record.terminal_start)
    )


def note_open(seen: SessionRecord, rollout: Callable[[], str | None]) -> None:
    """Keep the record of a Codex tab found open, `rollout` finding its
    conversation's file once it has one."""

    def keep(record: SessionRecord | None) -> SessionRecord | None:
        same = (
            record is not None
            and record.claude_pid == seen.claude_pid
            and record.proc_start == seen.proc_start
        )
        now = seen
        if record is not None:
            now = replace(seen, transcript_path=record.transcript_path)
            now.other = {**record.other, **seen.other}
        if record is not None and same:
            if (
                record.end_reason == CLOSED
                and time.time() - (record.ended_at or 0) < SETTLE_DELAY_SECONDS
            ):
                return None
            now.start_source = record.start_source
            if record.terminal_pid:
                # Its terminal gone, a client is another process's child until it ends.
                now.terminal_pid = record.terminal_pid
                now.terminal_start = record.terminal_start
        now.transcript_path = now.transcript_path or rollout()
        return None if now == record else now

    _update(seen.session_id, keep)


def note_left(session_id: str, pid: int, start: str) -> None:
    """The Codex tab of this process is no longer known by `session_id`: it shows
    another conversation, or its own is known at last."""
    if session_id.startswith(agents.CODEX_TAB_PREFIX):
        _path(session_id).unlink(missing_ok=True)
        return

    def leave(record: SessionRecord | None) -> SessionRecord | None:
        if (
            record is None
            or record.ended_at is not None
            or (record.claude_pid, record.proc_start) != (pid, start)
        ):
            return None
        record.ended_at, record.end_reason = time.time(), "resume"
        return record

    _update(session_id, leave)


def note_gone(session_id: str, pid: int, start: str) -> bool:
    """Date the end of a Codex tab whose process is gone while its terminal runs:
    closed, once the terminal has outlived it (`settle_closed_tabs`). Whether it
    did."""
    noted = False

    def close(record: SessionRecord | None) -> SessionRecord | None:
        nonlocal noted
        if (
            record is None
            or record.gone_at is not None
            or (record.claude_pid, record.proc_start) != (pid, start)
            or not _outlived_now(record)
        ):
            return None
        noted = True
        record.lost_at = time.time()
        return record

    _update(session_id, close)
    return noted


def all_records() -> list[SessionRecord]:
    directory = sessions_dir()
    if not directory.is_dir():
        return []
    records = (SessionRecord.load(p) for p in directory.glob("*.json"))
    return [r for r in records if r is not None]


def _config_dirs_path() -> Path:
    return state_dir() / "config-dirs.json"


def _config_dirs_of(records: list[SessionRecord]) -> list[str]:
    return list(
        dict.fromkeys(
            r.config_dir for r in records if r.agent == "claude" and r.config_dir
        )
    )


def _indexed(dirs: Any) -> list[str] | None:
    """The index's content, None when it is missing or not a list of directories."""
    if isinstance(dirs, list) and all(isinstance(d, str) for d in dirs):
        return dirs
    return None


def _index_config_dirs(*added: str) -> list[str]:
    """The index with `added` in it, rebuilt from the records when it cannot be
    read; changed under its lock: of two sessions starting at once, neither loses
    the other's directory."""

    def index(found: Any) -> list[str] | None:
        dirs = _indexed(found)
        if dirs is None:
            dirs = _config_dirs_of(all_records())
        elif all(d in dirs for d in added):
            return None
        return list(dict.fromkeys([*dirs, *added]))

    dirs: list[str] = state.update(_config_dirs_path(), index)
    return dirs


def config_dirs() -> list[str]:
    """The `CLAUDE_CONFIG_DIR`s of the records, from an index kept beside them:
    asked at each state change of each session, it reads no record."""
    dirs = _indexed(state.read_json(_config_dirs_path()))
    if dirs is not None:
        return dirs
    try:
        return _index_config_dirs()
    except OSError:
        return _config_dirs_of(all_records())


def is_interactive_session() -> bool:
    return not os.environ.get("CLAUDE_CODE_ENTRYPOINT", "cli").startswith("sdk")


def plugin_options() -> dict[str, str]:
    """The plugin's options as this hook process received them, by lowercase key."""
    return {
        name.removeprefix(PLUGIN_OPTION_PREFIX).lower(): value
        for name, value in os.environ.items()
        if name.startswith(PLUGIN_OPTION_PREFIX)
    }


def own_record() -> SessionRecord | None:
    """The record of the Claude session this process runs under, if any."""
    claude_pid = procs.find_claude_pid()
    if claude_pid is None:
        return None
    mine = [
        r
        for r in all_records()
        if r.agent == "claude" and r.claude_pid == claude_pid and r.running
    ]
    return max(mine, key=lambda r: r.started_at, default=None)


def record_start(hook_input: dict[str, Any]) -> SessionRecord | None:
    if not is_interactive_session():
        return None
    claude_pid = procs.find_claude_pid()
    terminal = procs.terminal_of(claude_pid or os.getpid())
    record = SessionRecord(
        session_id=hook_input["session_id"],
        cwd=hook_input.get("cwd") or os.getcwd(),
        transcript_path=hook_input.get("transcript_path"),
        config_dir=os.environ.get("CLAUDE_CONFIG_DIR") or None,
        claude_pid=claude_pid,
        proc_start=procs.proc_start(claude_pid) if claude_pid else None,
        terminal_id=os.environ.get("GHOSTTY_SURFACE_ID"),
        terminal=os.environ.get("TERM_PROGRAM"),
        terminal_pid=terminal[0] if terminal else None,
        terminal_start=terminal[1] if terminal else None,
        plugin_options=plugin_options(),
        plugin_version=__version__,
        start_source=hook_input.get("source"),
    )
    if not record.save():
        return None
    if record.config_dir:
        _index_config_dirs(record.config_dir)
    return record


def _conversation_back(record: SessionRecord) -> bool:
    """Whether the tab's entry in Claude's registry names no background job any
    more: Claude Code clears it when the conversation comes back."""
    own = [
        entry
        for entry in claude.live_sessions([record.config_dir])
        if entry.session_id == record.session_id
    ]
    return bool(own) and not any(entry.parked_job_id for entry in own)


def record_turn(hook_input: dict[str, Any]) -> None:
    """Keep up with options changed during the session (`/plugin configure`), the
    plugin updated under it (`/reload-plugins`) and a conversation back from the
    background job it was moved to, and record a session the plugin was loaded into
    after it started (no start hook)."""
    session_id = hook_input.get("session_id")
    if not session_id:
        return
    agents.native_id("claude", session_id)
    record = get(session_id)
    if record is None:
        record_start(hook_input)
        return
    options = plugin_options()
    back = record.parked_into is not None and _conversation_back(record)

    def keep_up(record: SessionRecord | None) -> SessionRecord | None:
        if record is None:
            return None
        up_to_date = (
            record.plugin_options == options and record.plugin_version == __version__
        )
        if up_to_date and not (back and record.parked_into):
            return None
        record.plugin_options = options
        record.plugin_version = __version__
        if back:
            record.parked_into = None
        return record

    _update(session_id, keep_up)


def record_end(hook_input: dict[str, Any]) -> SessionRecord | None:
    reason = hook_input.get("reason") or SIGNALLED

    def end(record: SessionRecord | None) -> SessionRecord | None:
        if record is None or record.end_reason == CLOSED:
            return None
        record.ended_at = time.time()
        record.end_reason = reason
        return record

    return _update(hook_input["session_id"], end)


@functools.cache
def _terminal_alive(pid: int, start: str) -> bool:
    """Cached: the records of one crash share a Ghostty, and `ps` is slow on macOS."""
    return procs.is_alive(pid, start)


def outlived_by_terminal(
    ended_at: float | None,
    terminal_pid: int | None,
    terminal_start: str | None,
    min_age: float,
) -> bool:
    """Whether the Ghostty a tab ran in still runs, `min_age` after the tab ended by a
    signal: the user closed the tab or its window, Ghostty did not crash."""
    return (
        ended_at is not None
        and time.time() - ended_at >= min_age
        and terminal_pid is not None
        and terminal_start is not None
        and _terminal_alive(terminal_pid, terminal_start)
    )


def _tab_closed(record: SessionRecord | None, min_age: float) -> bool:
    if record is None:
        return False
    if record.end_reason == SIGNALLED:
        gone_at = record.ended_at
    elif record.end_reason is None and record.looked_at and not record.running:
        gone_at = record.lost_at
    else:
        return False
    return outlived_by_terminal(
        gone_at, record.terminal_pid, record.terminal_start, min_age
    )


def settle_closed_tabs(min_age: float = SETTLE_DELAY_SECONDS) -> bool:
    """Record as closed the sessions whose tab was closed in a running Ghostty.
    Whether some Codex tab went too recently to tell."""

    def settle(record: SessionRecord | None) -> SessionRecord | None:
        if record is None or not _tab_closed(record, min_age):
            return None
        record.ended_at = record.gone_at
        record.end_reason = TAB_CLOSED
        return record

    recent = False
    for record in all_records():
        if _tab_closed(record, min_age):
            _update(record.session_id, settle)
        elif record.end_reason is None and _tab_closed(record, 0):
            recent = True
    return recent


def keep_close(previous: SessionRecord, closed: SessionRecord) -> None:
    """Do not close a thread that resumed between selection and launch."""

    def keep(current: SessionRecord | None) -> SessionRecord | None:
        if current == previous and current is not None and not current.running:
            current.end_reason = closed.end_reason
            current.ended_at = closed.ended_at
            return current
        return None

    _update(previous.session_id, keep)


def mark_closed(
    session_id: str, cwd: str, config_dir: str | None, claude_pid: int | None
) -> SessionRecord | None:
    """Record a session as deliberately closed, before its process is signalled."""

    def close(record: SessionRecord | None) -> SessionRecord:
        record = record or SessionRecord(
            session_id=session_id,
            agent="codex" if session_id.startswith(agents.CODEX_PREFIX) else "claude",
            cwd=cwd,
            config_dir=config_dir,
            claude_pid=claude_pid,
            proc_start=procs.proc_start(claude_pid) if claude_pid else None,
        )
        record.ended_at = time.time()
        record.end_reason = CLOSED
        return record

    return _update(session_id, close)


def prune(max_age_seconds: float) -> int:
    cutoff = time.time() - max_age_seconds
    state.drop_unreadable(sessions_dir(), SessionRecord.load, cutoff)
    removed = 0
    for record in all_records():
        # One with no end yet runs, or waits to be found gone and dated.
        gone_at = record.gone_at
        if gone_at is not None and gone_at < cutoff and not record.running:
            _path(record.session_id).unlink(missing_ok=True)
            removed += 1
    # The records are read under the index's lock: a session starting meanwhile
    # saves its record, then adds its directory under that lock.
    state.update(_config_dirs_path(), lambda _: _config_dirs_of(all_records()))
    return removed
