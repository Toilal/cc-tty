"""Find interrupted agent sessions and build the commands that resume them."""

from __future__ import annotations

import json
import shlex
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import ExitStack, suppress
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from uuid import UUID

from cc_tty import (
    agents,
    claude,
    codex,
    locks,
    naming,
    procs,
    registry,
    repos,
    runs,
    sessions,
)

BATCH_WINDOW_SECONDS = 120
IDLE_FOR_SUMMARY_SECONDS = 3600
# Two passes dating the lost at once would each date a part of one batch.
LOST_LOCK_SECONDS = 2.0


@dataclass
class Candidate:
    session_id: str
    cwd: str
    config_dir: str | None
    interrupted_at: float
    title: str | None = None
    run_id: str | None = None
    # The tab the session ran in, when known: one tab is restored once.
    surface: str | None = None
    # The conversation the tab resumes, when Claude moved its own to a background job.
    resume_id: str | None = None
    agent: runs.Kind = "claude"
    manual_only: bool = False
    # Whether a Codex ran on the shared daemon of its Codex home.
    shared: bool = False

    @property
    def label(self) -> str:
        return f"{self.title} ({self.session_id})" if self.title else self.session_id

    @property
    def account(self) -> str | None:
        return None if self.agent == "codex" else claude.account_email(self.config_dir)

    @property
    def resumes(self) -> str:
        return self.resume_id or self.session_id


def _known_config_dirs(records: Iterable[registry.SessionRecord]) -> list[str | None]:
    dirs: list[str | None] = [None, *claude.extra_config_dirs()]
    dirs += [r.config_dir for r in records if r.agent == "claude" and r.config_dir]
    return list(dict.fromkeys(dirs))


def _registry_pick(record: registry.SessionRecord, closed: bool) -> bool:
    if closed:
        return record.end_reason in registry.CLOSED_END_REASONS
    return not record.deliberately_ended


def _modified(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _transcript_of(
    record: registry.SessionRecord,
) -> tuple[Path | None, float | None]:
    """The session's transcript and when it was last written, without reading it."""
    if record.transcript_path:
        path = Path(record.transcript_path)
        if (written_at := _modified(path)) is not None:
            return path, written_at
    if record.agent != "claude":
        return None, None
    found = claude.find_transcript(record.config_dir, record.session_id)
    written_at = _modified(found) if found else None
    return (found, written_at) if written_at is not None else (None, None)


def _tab_of(record: registry.SessionRecord) -> str | None:
    """The tab the session ran in. With no terminal recorded, its surface is not
    its own: the hooks of a background job get the environment of Claude Code's
    daemon, the surface of whichever tab started it and no `TERM_PROGRAM`."""
    if record.terminal is None:
        return None
    if not procs.in_supported_terminal(record.terminal_id, record.terminal):
        return None
    return record.terminal_id


def _being_restored() -> set[str]:
    """What the tabs `restore` reopened a moment ago bring back, their launchers
    not started yet."""
    awaited = [
        r for r in runs.all_records() if r.awaited or (r.kind == "codex" and r.running)
    ]
    return {r.key for r in awaited} | {r.session_id for r in awaited if r.session_id}


def _codex_rollout(record: registry.SessionRecord, path: Path) -> bool:
    """Whether `path` holds the recorded conversation, in its Codex home."""
    if not record.config_dir:
        return False
    try:
        native = agents.native_id("codex", record.session_id)
        if str(UUID(native)) != native:
            return False
        path = path.resolve(strict=True)
        home = Path(record.config_dir)
        if (
            not home.is_absolute()
            or not path.is_relative_to(home / "sessions")
            or not path.name.startswith("rollout-")
            or not path.name.endswith((f"-{native}.jsonl", f"-{native}.jsonl.zst"))
            or not path.is_file()
        ):
            return False
        if path.suffix == ".zst":
            return True
        with path.open("rb") as stream:
            meta = json.loads(stream.readline(8 * 1024 * 1024))
        return bool(
            isinstance(meta, dict)
            and meta.get("type") == "session_meta"
            and isinstance(meta.get("payload"), dict)
            and meta["payload"].get("id") == native
        )
    except (OSError, ValueError, RuntimeError, TypeError):
        return False


def available(candidate: Candidate) -> bool:
    # Validate after batch selection. Missing files must never silently select
    # a different crash, or cancel the healthy members of an explicit batch.
    if candidate.agent != "codex":
        return True
    reason = _unavailable(registry.get(candidate.session_id))
    if reason:
        print(f"skipped {candidate.label}: {reason}", file=sys.stderr)
    return reason is None


def _unavailable(record: registry.SessionRecord | None) -> str | None:
    """Why Codex cannot resume the conversation of this tab."""
    if record is None:
        return "its record is gone"
    if record.unidentified:
        return "its Codex conversation was never known"
    if not record.config_dir:
        return "its Codex home is not known"
    known = Path(record.transcript_path) if record.transcript_path else None
    if known and _codex_rollout(record, known):
        return None
    native = agents.native_id("codex", record.session_id)
    found = codex.rollout(Path(record.config_dir), native, everywhere=True)
    if found and _codex_rollout(record, found):
        return None
    sessions_dir = Path(record.config_dir, "sessions")
    if known or found:
        return f"no matching file of its Codex conversation in {sessions_dir}"
    return (
        "no turn was ever taken in its Codex conversation, or its file is not in "
        f"{sessions_dir}"
    )


def _before_first_turn(
    record: registry.SessionRecord,
    launch: runs.RunRecord | None,
) -> registry.SessionRecord:
    """Codex can defer SessionStart until the first prompt after resume.
    If the launcher ended before then, its tab supersedes the old crash."""
    if (
        launch is None
        or launch.created_at < record.started_at
        or not launch.pid
        or not launch.restored_at
        or record.end_reason == "resume"
    ):
        return record
    reason = launch.end_reason
    if reason == runs.EXITED:
        reason = registry.CLOSED
    elif reason in (runs.INTERRUPTED, runs.CHILD_SIGNAL):
        reason = registry.SIGNALLED
    return replace(
        record,
        terminal_pid=launch.terminal_pid,
        terminal_start=launch.terminal_start,
        terminal_id=launch.terminal_id,
        ended_at=launch.ended_at,
        lost_at=launch.lost_at,
        end_reason=reason,
        ambiguous_exit=launch.ambiguous_exit,
    )


def _launcher_end(
    tabs: Iterable[runs.RunRecord], record: registry.SessionRecord
) -> registry.SessionRecord:
    """The user quit or closed what the tab ran: the Codex in it ended then, even with
    no look between that and the end of its terminal."""
    if record.agent != "codex" or record.end_reason:
        return record
    hosts = [
        tab
        for tab in tabs
        if tab.session_id in (None, record.session_id)
        and runs.hosted_codex(tab, record)
    ]
    if len(hosts) != 1:
        return record
    [host] = hosts
    if host.end_reason == runs.EXITED:
        return replace(record, ended_at=host.ended_at, end_reason=registry.CLOSED)
    if host.end_reason in registry.CLOSED_END_REASONS:
        return replace(record, ended_at=host.ended_at, end_reason=host.end_reason)
    return record


def _command_history(
    tabs: Iterable[runs.RunRecord], record: registry.SessionRecord
) -> tuple[registry.SessionRecord, runs.RunRecord | None]:
    """Only a unique confirmed host gives a thread a command alias.
    A possible host's close can still rule out automatic crash recovery.
    Selection alone never writes that evidence to the saved thread.
    """
    possible = [
        tab
        for tab in tabs
        if tab.session_id in (None, record.session_id)
        and runs.codex_overlap(tab, record)
    ]
    confirmed = [tab for tab in possible if runs.hosted_codex(tab, record)]
    bound = [tab for tab in possible if tab.session_id]
    choices = [tab for tab in confirmed if tab.session_id] or bound or confirmed
    command = choices[0] if len(choices) == 1 else None
    if not record.end_reason:
        # A saved binding outweighs an inferred host. Multiple unbound
        # complete matches cannot identify the user's command.
        evidence = choices or possible
        if not bound and len(confirmed) > 1:
            evidence = []
        closed = max(
            (tab for tab in evidence if tab.end_reason in registry.CLOSED_END_REASONS),
            key=lambda tab: tab.ended_at or 0,
            default=None,
        )
        if closed:
            record = replace(
                record, ended_at=closed.ended_at, end_reason=closed.end_reason
            )
    return record, command


def _turnless(record: registry.SessionRecord) -> bool:
    """A Codex conversation that took no turn, which nothing can resume."""
    if record.unidentified:
        return True
    if not record.looked_at or record.transcript_path or not record.config_dir:
        return False
    native = agents.native_id("codex", record.session_id)
    return codex.rollout(Path(record.config_dir), native, everywhere=True) is None


def resumable(candidate: Candidate) -> bool:
    """Whether there was anything to resume: not in a Codex tab that took no turn."""
    if candidate.agent != "codex":
        return True
    record = registry.get(candidate.session_id)
    return record is None or not _turnless(record)


def _stands_for(thread: registry.SessionRecord, command: runs.RunRecord) -> bool:
    """Whether the Codex conversation a command ran comes back in its place: not when
    it took no turn, nor when the user left it and the command went on."""
    left = (
        thread.deliberately_ended
        and thread.ended_at is not None
        and thread.ended_at < command.interrupted_at() - registry.SETTLE_DELAY_SECONDS
    )
    return thread.running or not (left or _turnless(thread))


def preserve_close(previous: runs.RunRecord) -> None:
    """An explicit command retry will reuse the run key and erase its old
    terminal data. Preserve only closes already inferred for inactive threads.
    """
    live = {r.session_id for r in codex.live()}
    tabs = runs.all_records()
    for thread in registry.all_records():
        if (
            thread.end_reason
            or not runs.codex_overlap(previous, thread)
            or thread.running
            or thread.session_id in live
        ):
            continue
        selected, _ = _command_history(tabs, thread)
        if selected.end_reason in registry.CLOSED_END_REASONS:
            registry.keep_close(thread, selected)


def from_registry(
    since: float, closed: bool = False, *, explicit: Iterable[str] = ()
) -> list[Candidate]:
    """Sessions the hooks recorded as interrupted, or as closed with `closed`."""
    records = registry.all_records()
    live = claude.live_session_ids(_known_config_dirs(records))
    live.update(r.session_id for r in codex.live())
    tabs = runs.all_records()
    commands: dict[str, list[runs.RunRecord]] = {}
    for tab in tabs:
        if tab.kind == "command" and tab.terminal_id:
            commands.setdefault(tab.terminal_id, []).append(tab)
    launches = {
        r.session_id: r
        for r in sorted(tabs, key=lambda r: r.created_at)
        if r.kind == "codex" and r.session_id and r.pid and r.end_reason != runs.FAILED
    }

    being_restored = _being_restored()
    candidates = []
    for record in records:
        # Inferred end times must never mask a live process.
        if (
            record.running
            or record.session_id in live
            or record.session_id in being_restored
        ):
            continue
        launch = launches.get(record.session_id)
        beside = commands.get(record.terminal_id or "", ())
        if any(runs.codex_overlap(t, record) for t in beside) and _turnless(record):
            # The command that started it does again.
            continue
        record, command = _command_history(beside, record)
        record = _launcher_end(tabs, _before_first_turn(record, launch))
        if command and not _stands_for(record, command):
            command = None
        if not _registry_pick(record, closed):
            continue
        gone_at = record.gone_at
        if gone_at is not None and gone_at < since:
            continue
        if record.agent == "codex":
            if (
                not closed
                and record.session_id not in explicit
                and (
                    record.ambiguous_exit
                    or not record.terminal_pid
                    or not record.terminal_start
                    or procs.is_alive(record.terminal_pid, record.terminal_start)
                )
            ):
                continue
        transcript, written_at = _transcript_of(record)
        # Gone with no end recorded, and not dated yet (`date_lost`): its last sign.
        interrupted_at = gone_at or written_at or record.started_at
        if interrupted_at < since:
            continue
        title = record.name or (launch.name if launch else None)
        if record.agent == "claude" and transcript:
            title = claude.transcript_title(transcript)
        candidates.append(
            Candidate(
                agent=record.agent,
                run_id=command.run_id if command else None,
                session_id=record.session_id,
                cwd=record.cwd,
                config_dir=record.config_dir,
                interrupted_at=interrupted_at,
                title=title,
                surface=_tab_of(record),
                shared=bool(record.shared),
            )
        )
    return candidates


def from_transcripts(
    since: float, config_dirs: Iterable[str | None]
) -> list[Candidate]:
    """Hook-less fallback: transcripts written recently whose session no longer runs."""
    config_dirs = list(dict.fromkeys(config_dirs))
    live = claude.live_session_ids(config_dirs)
    ended = {r.session_id for r in registry.all_records() if r.deliberately_ended}
    skipped = live | ended | _being_restored()
    candidates = []
    for config_dir in config_dirs:
        for path in claude.recent_transcripts(config_dir, since):
            if path.stem in skipped or not registry.allows_claude_fallback(path.stem):
                continue
            info = claude.read_transcript(path)
            if not info.interactive or not info.cwd:
                continue
            candidates.append(
                Candidate(
                    session_id=info.session_id,
                    cwd=info.cwd,
                    config_dir=config_dir,
                    interrupted_at=info.mtime,
                    title=info.title,
                )
            )
    return candidates


@dataclass
class _Lost:
    """A session or tab whose process went with no end recorded."""

    last_alive: float
    terminal: tuple[int, str]
    date: Callable[[float], None]
    # Codex's shared daemon goes on writing the conversation of a tab that went.
    outlived: bool = False


def _terminal_of(record: registry.SessionRecord | runs.RunRecord) -> tuple[int, str]:
    return record.terminal_pid or 0, record.terminal_start or ""


def _taken_down(
    session_records: list[registry.SessionRecord],
    tabs: list[runs.RunRecord],
    lost: list[_Lost],
) -> dict[tuple[int, str], float]:
    """Per Ghostty that no longer runs, the last end a signal gave what ran under
    it: when it went, taking the rest down with it. Unless something under it lived
    on: that end was one tab's."""
    signalled = [
        (r.ended_at, _terminal_of(r))
        for r in session_records
        if r.end_reason == registry.SIGNALLED
    ]
    signalled += [
        (t.ended_at, _terminal_of(t))
        for t in tabs
        if t.end_reason in (runs.INTERRUPTED, runs.CHILD_SIGNAL)
        and not t.ambiguous_exit
    ]
    went: dict[tuple[int, str], float] = {}
    for ended_at, (pid, start) in signalled:
        if (
            ended_at is None
            or not (pid and start)
            or registry.outlived_by_terminal(ended_at, pid, start, 0)
        ):
            continue
        went[pid, start] = max(ended_at, went.get((pid, start), ended_at))
    alive = [(r.started_at, _terminal_of(r)) for r in session_records]
    alive += [(t.created_at, _terminal_of(t)) for t in tabs]
    alive += [(item.last_alive, item.terminal) for item in lost if not item.outlived]
    for alive_at, terminal in alive:
        if alive_at - registry.SETTLE_DELAY_SECONDS > went.get(terminal, alive_at):
            del went[terminal]
    return went


def _dates(
    lost: list[_Lost],
    taken_down: dict[tuple[int, str], float],
    boot: float | None,
    watched: bool,
) -> list[float]:
    """When each went: with its Ghostty, when that recorded the end of others (some
    end hooks ran, not all); else, last alive before the boot, at the latest at
    the shutdown; else when the last of those found together was last alive.

    Unless `watched`: nothing tells then since when each is gone, and each went
    when it was last alive."""
    after_boot = [
        item.last_alive for item in lost if boot is None or item.last_alive >= boot
    ]
    together = max(after_boot, default=0.0)
    dates = []
    for item in lost:
        with_terminal = taken_down.get(item.terminal)
        if with_terminal is not None:
            dates.append(with_terminal)
        elif not watched:
            dates.append(item.last_alive)
        elif boot is not None and item.last_alive < boot:
            dates.append(boot)
        else:
            dates.append(together)
    return dates


def _lost_sessions(
    records: list[registry.SessionRecord], live: set[str]
) -> Iterator[_Lost]:
    for record in records:
        if record.ended_at is not None:
            continue
        if record.running or record.session_id in live:
            if record.lost_at is not None:
                registry.note_lost(record.session_id, None)
        elif record.lost_at is None:
            written_at = _transcript_of(record)[1]
            yield _Lost(
                max(written_at or 0.0, record.started_at),
                _terminal_of(record),
                partial(registry.note_lost, record.session_id),
                outlived=bool(record.shared),
            )


def _lost_tabs(tabs: list[runs.RunRecord]) -> Iterator[_Lost]:
    for tab in tabs:
        if tab.running and tab.lost_at is not None:
            runs.note_lost(tab.run_id, None)
        elif tab.lost and tab.lost_at is None:
            yield _Lost(
                max(tab.written_at(), _session_written_at(tab) or 0.0),
                _terminal_of(tab),
                partial(runs.note_lost, tab.run_id),
            )


def date_lost() -> None:
    """Date, once, the sessions and tabs whose process went with no end recorded
    (a power loss, a freeze, SIGKILL: no hook, no handler ran). Those found gone
    together went together, however long each had been idle: one batch. One dated
    by mistake, that runs after all, loses its date.

    The lock's file tells an earlier pass ran: what is found gone now was alive
    then. Without one (the first pass of an install, or of the first version that
    dates), records left with no end for days would all be dated at the last boot."""
    lock = registry.state_dir() / "lost.lock"
    watched = lock.exists()
    with ExitStack() as stack:
        with suppress(locks.Held):
            stack.enter_context(locks.exclusive(lock, LOST_LOCK_SECONDS))
        with procs.snapshot():
            session_records = registry.all_records()
            tabs = runs.all_records()
            live = claude.live_session_ids(_known_config_dirs(session_records))
            live.update(r.session_id for r in codex.live())
            lost = [*_lost_sessions(session_records, live), *_lost_tabs(tabs)]
            if not lost:
                return
            taken_down = _taken_down(session_records, tabs, lost)
        boot = procs.boot_time() if watched else None
        for item, date in zip(lost, _dates(lost, taken_down, boot, watched)):
            item.date(date)


def settle(min_age: float = registry.SETTLE_DELAY_SECONDS) -> None:
    """Record what no hook and no launcher could: the tabs closed in a Ghostty that
    still runs, and when the sessions and tabs gone with no end went."""
    date_lost()
    runs.settle_closed_tabs(min_age)


def scan_config_dirs(extra: Iterable[str]) -> list[str | None]:
    return [*_known_config_dirs(registry.all_records()), *extra]


def last_batch(
    candidates: list[Candidate], window: float = BATCH_WINDOW_SECONDS
) -> list[Candidate]:
    """Sessions interrupted together with the most recent one (e.g. one crash), or
    closed together (e.g. one window)."""
    if not candidates:
        return []
    latest = max(c.interrupted_at for c in candidates)
    return [c for c in candidates if latest - c.interrupted_at <= window]


def filter_account(candidates: list[Candidate], pattern: str | None) -> list[Candidate]:
    if not pattern:
        return candidates
    needle = pattern.lower()
    return [c for c in candidates if needle in (c.account or "").lower()]


def filter_repo(candidates: list[Candidate], path: str | None) -> list[Candidate]:
    """The sessions of the repository holding `path`, its worktrees' included; none
    for a path outside any repository."""
    if not path:
        return candidates
    root = repos.repo_root(path)
    if root is None:
        return []
    roots: dict[str, Path | None] = {}
    for c in candidates:
        if c.cwd not in roots:
            roots[c.cwd] = repos.repo_root(c.cwd)
    return [c for c in candidates if roots[c.cwd] == root]


class NoMatch(LookupError):
    """No candidate goes by this name or id."""

    def __init__(self, query: str) -> None:
        super().__init__(query)
        self.query = query


def _ids(candidate: Candidate) -> list[str]:
    found = [candidate.session_id, candidate.resumes, candidate.run_id]
    if candidate.run_id:
        found.append(f"run:{candidate.run_id}")
    return [i for i in found if i]


def _matching(candidates: list[Candidate], query: str) -> list[Candidate]:
    name = query.removeprefix(runs.TITLE_PREFIX.strip()).strip()
    named = [
        c
        for c in candidates
        if c.title is not None and (c.title == query or (c.run_id and c.title == name))
    ]
    if named:
        return named
    exact = [c for c in candidates if query in _ids(c)]
    if exact or len(query) < sessions.MIN_ID_PREFIX:
        return exact
    return [c for c in candidates if any(i.startswith(query) for i in _ids(c))]


def select(candidates: list[Candidate], queries: list[str]) -> list[Candidate]:
    """The candidates each query names: by title (a command tab's with or without
    its `▶ `), else by id, else by id prefix. Raises NoMatch for a query that
    names none."""
    chosen: dict[int, Candidate] = {}
    for query in queries:
        found = _matching(candidates, query)
        if not found:
            raise NoMatch(query)
        chosen.update((id(c), c) for c in found)
    return [c for c in candidates if id(c) in chosen]


def _run_pick(record: runs.RunRecord, closed: bool) -> bool:
    # A Codex run is launch metadata only. Only its session can be resumed.
    if record.kind == "codex":
        return False
    if record.kind == "claude" and not record.session_id and record.prompt is None:
        return False
    if closed:
        return record.end_reason in registry.CLOSED_END_REASONS
    return record.interrupted


def _session_written_at(record: runs.RunRecord) -> float | None:
    """When the session of a Claude tab was last written to."""
    if record.kind != "claude" or not record.session_id:
        return None
    transcript = claude.find_transcript(record.config_dir, record.session_id)
    return _modified(transcript) if transcript else None


def from_runs(
    since: float, closed: bool = False, *, explicit: Iterable[str] = ()
) -> list[Candidate]:
    """Tabs cc-tty opened that a signal ended, or that were closed with `closed`:
    Claude sessions and commands. A Claude tab whose session went on elsewhere
    since is left to that session's own record: one that runs, or that started
    again after the tab ended. With no record of it (no hook of cc-tty's ran),
    an interrupted tab is dated by what its session wrote after it ended: one
    end is seen from both sides moments apart at most."""
    looked_at = [r for r in registry.all_records() if r.looked_at]
    records = []
    for r in runs.all_records():
        if r.running or r.awaited:
            continue
        if (
            r.kind == "codex"
            and not r.session_id
            and r.interrupted
            and not closed
            and r.interrupted_at() >= since
            and not any(runs.codex_overlap(r, seen) for seen in looked_at)
        ):
            print(f"skipped {r.key}: missing Codex session ID", file=sys.stderr)
        if _run_pick(r, closed):
            records.append(r)
    sessions_recorded = {r.session_id: r for r in registry.all_records()}
    live = claude.live_session_ids(_known_config_dirs(sessions_recorded.values()))
    candidates = []
    for record in records:
        manual_only = False
        if record.kind == "command":
            if record.session_id and record.session_id.startswith(agents.CODEX_PREFIX):
                bound = sessions_recorded.get(record.session_id)
                if bound is None and record.interrupted_at() >= since:
                    print(
                        f"skipped {record.key}: missing Codex thread record",
                        file=sys.stderr,
                    )
                if bound is None or _stands_for(bound, record):
                    continue
            threads = [
                r
                for r in sessions_recorded.values()
                if runs.codex_overlap(record, r) and _stands_for(r, record)
            ]
            if any(runs.hosted_codex(record, r) for r in threads):
                continue
            # Incomplete process identity cannot tell whether the command
            # launched this thread. Never infer ownership from shell text.
            manual_only = record.ambiguous_exit or bool(threads)
            if manual_only and record.key not in explicit:
                if record.interrupted_at() >= since:
                    option = "--closed " if closed else ""
                    print(
                        f"skipped {record.key}: possible Codex launch. "
                        f"Inspect with cc-tty restore {option}--dry-run {record.key}",
                        file=sys.stderr,
                    )
                continue
        interrupted_at = record.interrupted_at()
        gone_at = record.gone_at
        if record.kind == "claude" and record.session_id:
            if record.session_id in live:
                continue
            session = sessions_recorded.get(record.session_id)
            if session is None and not registry.allows_claude_fallback(
                record.session_id
            ):
                continue
            if gone_at is not None:
                if session is not None and session.started_at > gone_at:
                    continue
                written_at = None if closed else _session_written_at(record)
                if written_at and written_at - gone_at > BATCH_WINDOW_SECONDS:
                    interrupted_at = written_at
        if interrupted_at < since:
            continue
        candidates.append(
            Candidate(
                session_id=record.key,
                agent=record.kind,
                manual_only=manual_only,
                cwd=record.cwd,
                config_dir=record.config_dir,
                interrupted_at=interrupted_at,
                title=record.name,
                run_id=record.run_id,
                surface=record.terminal_id,
            )
        )
    return candidates


def merge(*groups: Iterable[Candidate]) -> list[Candidate]:
    """One candidate per session, and per tab: the tab cc-tty opened first, which
    restarts what it ran (a command may resume a Claude session itself); of two
    tabs that ran one session, the last interrupted."""
    merged: dict[str, Candidate] = {}
    for group in groups:
        for candidate in group:
            kept = merged.get(candidate.session_id)
            if (
                kept is None
                or (candidate.run_id and not kept.run_id)
                or (
                    candidate.run_id and candidate.interrupted_at >= kept.interrupted_at
                )
            ):
                merged[candidate.session_id] = candidate
    opened = {c.surface for c in merged.values() if c.run_id and c.surface}
    return [
        c
        for c in merged.values()
        if c.agent == "codex" or c.run_id or c.surface not in opened
    ]


def follow_parked(candidates: list[Candidate]) -> list[Candidate]:
    """A tab whose conversation Claude moved to a background job resumes that job's
    conversation, in the tab's place, rather than its own, left behind; the job is
    no tab of its own. A conversation that went on elsewhere, still running or
    ended, leaves its tab nothing to reopen."""
    by_id = {c.session_id: c for c in candidates}
    moved: dict[str, str] = {}
    for candidate in candidates:
        record = registry.get(candidate.session_id)
        if record is not None and record.parked_into:
            moved[candidate.session_id] = record.parked_into
    resumed_by_tab = {job for job in moved.values() if job in by_id}
    followed = []
    for candidate in candidates:
        if candidate.session_id in resumed_by_tab:
            continue
        job = moved.get(candidate.session_id)
        if job is not None:
            if job not in by_id:
                continue
            candidate.resume_id = job
            candidate.config_dir = by_id[job].config_dir
            candidate.title = by_id[job].title or candidate.title
        followed.append(candidate)
    return followed


def resume_claude_command(candidate: Candidate) -> str:
    """The shell command resuming the session, run in its directory."""
    resume = shlex.join(agents.resume("claude", candidate.resumes))
    return f"{claude.account_env(candidate.config_dir)} && {resume}"


def resume_command(candidate: Candidate) -> str:
    """The resume command as a one-liner to paste into a terminal."""
    if candidate.agent == "codex":
        assert candidate.config_dir
        shared = candidate.shared
        command = shlex.join(agents.resume("codex", candidate.session_id, shared))
        home = f"CODEX_HOME={shlex.quote(candidate.config_dir)}"
        steps = [f"cd {shlex.quote(candidate.cwd)}", f"{home} {command}"]
        if shared:
            start = shlex.join(naming.daemon_start(agents.launch("codex", shared=True)))
            steps.insert(1, f"{home} {start} >/dev/null")
        return " && ".join(steps)
    return f"cd {shlex.quote(candidate.cwd)} && {resume_claude_command(candidate)}"


@dataclass
class Summary:
    last_active: float
    last_prompt: str | None = None
    last_reply: str | None = None


def summary(candidate: Candidate) -> Summary:
    """Where the session stopped; a command tab, which has no transcript, last
    worked when it was interrupted."""
    if candidate.agent == "codex":
        return Summary(candidate.interrupted_at)
    transcript = claude.find_transcript(candidate.config_dir, candidate.resumes)
    if transcript is None:
        return Summary(candidate.interrupted_at)
    activity = claude.read_activity(transcript)
    return Summary(
        activity.last_active or candidate.interrupted_at,
        activity.last_prompt,
        activity.last_reply,
    )


def long_idle(summaries: Iterable[Summary], now: float | None = None) -> bool:
    """Whether even the latest of these sessions stopped working long ago: back
    the next day, rather than after a crash."""
    latest = max((s.last_active for s in summaries), default=None)
    now = time.time() if now is None else now
    return latest is not None and now - latest >= IDLE_FOR_SUMMARY_SECONDS


def default_since(hours: float) -> float:
    return time.time() - hours * 3600
