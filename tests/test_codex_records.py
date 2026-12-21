"""The records kept of Codex tabs, and the restore that reads them."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from cc_tty import (
    agents,
    attention,
    codex,
    codex_tabs,
    codex_title,
    layout,
    names,
    naming,
    procs,
    registry,
    repos,
    restore,
    runs,
    sessions,
)
from cc_tty.cli import main
from cc_tty.commands import hook
from cc_tty.waiting import roster
from tests.test_codex_parity import (
    hooks,  # noqa: F401
    presence,  # noqa: F401
)
from tests.test_codex_tabs import (
    daemon,  # noqa: F401
    machine,  # noqa: F401
    titled,
)

GHOSTTY = 9000


@pytest.fixture
def desk(machine, isolated_home, monkeypatch):  # noqa: F811
    """A Ghostty holding Codex tabs that can close, or go with it."""
    monkeypatch.setattr(codex_tabs, "time", time)
    registry._terminal_alive.cache_clear()
    desk = SimpleNamespace(
        terminal="t1",
        running=True,
        opened=[],
        titles=[],
        repo=machine.repo,
        home=isolated_home / ".codex",
        daemons=[],
        daemon_starts=True,
    )
    known = procs.is_alive
    monkeypatch.setattr(
        procs,
        "is_alive",
        lambda pid, start=None: (
            desk.running and start == desk.terminal
            if pid == GHOSTTY
            else known(pid, start)
        ),
    )
    monkeypatch.setattr(procs, "terminal_of", lambda pid: (GHOSTTY, desk.terminal))

    def start_daemon(command: list[str], env: dict[str, str]) -> None:
        desk.daemons.append(env["CODEX_HOME"])
        desk.daemon_env = env
        if not desk.daemon_starts:
            raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(naming, "start_daemon", start_daemon)
    backend = SimpleNamespace(
        available=lambda: True,
        layout=lambda: desk.titles,
        open_tabs=lambda commands, target: desk.opened.append(commands),
        caller_window_tabs=lambda: None,
        close=lambda session, closing: close(session.pid, closing),
    )
    monkeypatch.setattr("cc_tty.terminals.backend", lambda: backend)

    def close(pid: int, closing: Callable[[], None]) -> bool:
        closing()
        # The watcher looks before the tab's processes are gone.
        sessions.live()
        del machine.alive[pid]
        return True

    binary = isolated_home / "bin" / "codex"
    binary.parent.mkdir()
    binary.write_text("#!/bin/sh\n")
    binary.chmod(0o700)
    monkeypatch.setenv("PATH", f"{binary.parent}{os.pathsep}{os.environ['PATH']}")

    def client(pid, *args, cwd=desk.repo):
        machine.client(pid, *args, cwd=cwd, started_at=time.time() - 60 + pid / 100)

    def crash() -> None:
        machine.alive.clear()
        desk.running = False
        registry._terminal_alive.cache_clear()

    def reboot(terminal: str) -> None:
        desk.running, desk.terminal = True, terminal

    def restored() -> list[list[runs.RunRecord]]:
        """The tabs opened, per window."""
        tabs = [r for r in runs.all_records() if r.awaited]
        return [
            [next(t for t in tabs if t.run_id in line) for line in window]
            for window in desk.opened
        ]

    desk.client, desk.crash, desk.reboot = client, crash, reboot
    desk.close = machine.alive.pop

    def unverified(pid: int) -> None:
        """A client whose marker ties it to no conversation any more."""
        machine.alive[pid] = replace(machine.alive[pid], marked=True)

    desk.unverified = unverified
    desk.restored = restored
    return desk


def conversation(desk, turn: bool = True, thread: str | None = None) -> str:
    thread = thread or str(uuid4())
    if turn:
        rollout = desk.home / f"sessions/2026/12/16/rollout-now-{thread}.jsonl"
        rollout.parent.mkdir(parents=True, exist_ok=True)
        meta = {"type": "session_meta", "payload": {"id": thread}}
        rollout.write_text(json.dumps(meta) + "\n")
    return thread


def claude(session_id: str, cwd: Path) -> None:
    registry.SessionRecord(
        session_id,
        str(cwd),
        started_at=time.time() - 60,
        claude_pid=2**22 + 1,
        proc_start="gone",
        terminal_pid=GHOSTTY,
        terminal_start="t1",
    ).save()


def record_of(thread: str) -> registry.SessionRecord:
    record = registry.get(f"codex_{thread}")
    assert record is not None
    return record


def launched(kind: str, command: str = "codex") -> runs.RunRecord:
    """The tab of pid 10, as its launcher records it."""
    run = runs.create(kind, "/", command, name="api")
    run.cwd = str(Path.home() / "api")
    run.pid = 2**22 + 1
    run.created_at = time.time() - 100
    run.terminal_id, run.terminal_pid, run.terminal_start = "0x10", GHOSTTY, "t1"
    run.save()
    return run


# What is recorded


def test_a_look_records_a_hand_typed_codex(desk) -> None:
    thread = conversation(desk)
    desk.client(10, "--no-daemon", "resume", thread)
    sessions.live()
    record = record_of(thread)
    assert record.agent == "codex"
    assert (record.name, record.cwd) == ("api", str(desk.repo))
    assert (record.config_dir, record.shared) == (str(desk.home), False)
    assert (record.claude_pid, record.terminal_id) == (10, "0x10")
    assert (record.terminal_pid, record.terminal_start) == (GHOSTTY, "t1")


@pytest.mark.parametrize(
    ("args", "shared"),
    [
        ((), True),
        (("--no-daemon",), False),
        (("--remote", "unix://"), True),
        (("--remote", "ws://host"), False),
        (("-c", "model=x"), False),
        (("--profile", "lab"), False),
        (("--no-daemon", "--remote", "unix://"), False),
        (("--remote", "unix://", "-c", "model=x"), True),
        (("-m", "x"), True),
    ],
)
def test_the_record_tells_how_codex_ran(desk, args, shared) -> None:
    thread = conversation(desk)
    desk.client(10, *args, "resume", thread)
    sessions.live()
    assert record_of(thread).shared is shared


def test_a_tab_of_an_unknown_conversation_is_recorded_until_it_is_known(
    desk, monkeypatch
) -> None:
    desk.client(10, "--no-daemon")
    sessions.live()
    [before] = registry.all_records()
    assert (before.unidentified, before.name) == (True, "api")

    thread = conversation(desk)
    desk.client(10, "--no-daemon", "resume", thread)
    sessions.live()
    [after] = registry.all_records()
    assert after.session_id == f"codex_{thread}"
    assert (after.name, after.started_at) == ("api", pytest.approx(before.started_at))


def test_a_tab_that_changes_conversation_leaves_the_other(desk, monkeypatch) -> None:
    first, second = conversation(desk), conversation(desk)
    desk.client(10, "--no-daemon", "resume", first)
    sessions.live()
    told = registry.replace(record_of(first), session_id=f"codex_{second}")
    monkeypatch.setattr(codex, "live", lambda: [told])
    sessions.live()
    assert record_of(first).end_reason == "resume"
    assert record_of(second).running


@pytest.mark.parametrize("clients", [1, 2])
def test_records_are_written_only_when_they_change(desk, clients) -> None:
    thread = conversation(desk)
    for pid in range(10, 10 + clients):
        desk.client(pid, "--no-daemon", "resume", thread)
    sessions.live()
    sessions.live()

    def written() -> list[int]:
        return [f.stat().st_mtime_ns for f in registry.sessions_dir().glob("*.json")]

    before = written()
    sessions.live()
    assert written() == before


def test_a_hook_keeps_what_a_look_found(desk, monkeypatch) -> None:
    thread = conversation(desk)

    def start() -> None:
        codex.record(
            {
                "hook_event_name": "SessionStart",
                "session_id": thread,
                "cwd": str(desk.repo),
                "source": "resume",
            }
        )

    monkeypatch.setattr(procs, "codex_tui", lambda: (10, "start 10"))
    monkeypatch.setenv("GHOSTTY_SURFACE_ID", "0x10")
    monkeypatch.setenv("TERM_PROGRAM", "ghostty")
    monkeypatch.setenv("CODEX_HOME", str(desk.home))
    desk.client(10, "--no-daemon", "resume", thread)
    start()
    assert (record_of(thread).name, record_of(thread).shared) == (None, False)
    sessions.live()
    start()
    assert (record_of(thread).name, record_of(thread).shared) == ("api", False)


@pytest.mark.parametrize("terminal", [True, False])
def test_a_snapshot_records_the_tabs(desk, monkeypatch, terminal) -> None:
    from cc_tty import terminals

    monkeypatch.setattr(terminals.backend(), "available", lambda: terminal)
    desk.client(10, "--no-daemon", "resume", thread := conversation(desk))
    main(["snapshot"])
    assert record_of(thread).name == "api"


@pytest.mark.parametrize(
    ("event", "looks"),
    [
        ({"hook_event_name": "SessionStart"}, [(hook.START_SNAPSHOT_INTERVAL,)]),
        ({"hook_event_name": "Stop"}, [()]),
        ({"hook_event_name": "UserPromptSubmit"}, []),
        ({"hook_event_name": "Stop", "agent_id": "x"}, []),
    ],
)
def test_a_codex_hook_looks_at_the_tabs(monkeypatch, event, looks) -> None:
    asked: list[tuple[object, ...]] = []
    monkeypatch.setattr(hook, "_snapshot_soon", lambda *every: asked.append(every))
    monkeypatch.setattr("sys.stdin", SimpleNamespace(read=lambda: json.dumps(event)))
    assert main(["hook", "codex"]) == 0
    assert asked == looks


@pytest.mark.parametrize("looked", [True, False])
@pytest.mark.parametrize("left", ["quit", "another conversation"])
def test_a_codex_the_hooks_follow_ends_under_the_name_a_look_gave(
    desk, monkeypatch, looked, left
) -> None:
    def hears(event: str, thread: str) -> None:
        payload = {"hook_event_name": event, "session_id": thread}
        codex.record({**payload, "cwd": str(desk.repo), "source": "startup"})

    monkeypatch.setattr(procs, "codex_tui", lambda: (10, "start 10"))
    monkeypatch.setenv("GHOSTTY_SURFACE_ID", "0x10")
    monkeypatch.setenv("TERM_PROGRAM", "ghostty")
    monkeypatch.setenv("CODEX_HOME", str(desk.home))
    desk.client(10, "--no-daemon")
    thread = conversation(desk)
    hears("SessionStart", thread)
    if looked:
        sessions.live()
    if left == "quit":
        hears("SessionEnd", thread)
    else:
        hears("SessionStart", conversation(desk))
    ended = record_of(thread)
    assert ended.end_reason == (registry.CLOSED if left == "quit" else "resume")
    assert ended.name == ("api" if looked else None)


# Closed or interrupted


def test_a_crash_reopens_claude_and_codex_once_each(desk, capsys) -> None:
    claude("one", desk.repo)
    local, shared = conversation(desk), conversation(desk)
    desk.client(10, "--no-daemon", "resume", local)
    desk.client(11, "resume", shared)
    sessions.live()
    desk.crash()
    desk.reboot("t2")
    for _ in range(2):
        assert main(["restore", "--target", "new-window"]) == 0
    [tabs] = desk.restored()
    commands = {t.session_id: shlex.split(t.command)[1:] for t in tabs}
    assert commands.pop("one")
    assert commands == {
        f"codex_{local}": ["--no-daemon", "resume", local],
        f"codex_{shared}": [*naming.ATTACHED, "resume", shared],
    }


@pytest.mark.parametrize("looked", [True, False])
def test_a_tab_closed_on_purpose_is_only_offered_closed(desk, capsys, looked) -> None:
    closed, kept = conversation(desk), conversation(desk)
    desk.client(10, "resume", closed)
    desk.client(11, "resume", kept)
    sessions.live()
    desk.close(10)
    if looked:
        sessions.live()
        assert record_of(closed).lost_at
        registry.settle_closed_tabs(0)
        desk.crash()
        desk.reboot("t2")
    main(["restore", "--all", "--dry-run"])
    out = capsys.readouterr().out
    assert closed not in out
    assert (kept in out) == looked
    main(["restore", "--closed", "--dry-run"])
    out = capsys.readouterr().out
    assert closed in out
    assert kept not in out


def test_a_tab_gone_just_before_its_terminal_went_with_it(desk, capsys) -> None:
    desk.client(10, "resume", thread := conversation(desk))
    sessions.live()
    desk.close(10)
    sessions.live()
    runs.settle_closed_tabs()
    assert record_of(thread).end_reason is None
    desk.crash()
    main(["restore", "--dry-run"])
    assert thread in capsys.readouterr().out


def test_a_tab_just_gone_is_settled_later(desk, monkeypatch) -> None:
    later = []
    monkeypatch.setattr(runs, "settle_later", lambda: later.append(1))
    desk.client(10, "resume", thread := conversation(desk))
    sessions.live()
    desk.close(10)
    sessions.live()
    sessions.live()
    assert later == [1]
    restore.settle()
    assert later == [1, 1]
    monkeypatch.setattr(registry, "SETTLE_DELAY_SECONDS", 0)
    restore.settle(min_age=0)
    record = record_of(thread)
    assert record.end_reason == registry.TAB_CLOSED
    assert record.ended_at == record.lost_at
    assert later == [1, 1]


def test_a_look_forgets_the_tabs_gone(desk) -> None:
    desk.client(10, "resume", conversation(desk))
    sessions.live()
    desk.close(10)
    sessions.live()
    assert names.ended() == []


@pytest.mark.parametrize("meanwhile", ["another tab", "a Claude session", "nothing"])
def test_a_tab_closed_is_noted_whoever_is_named_next(desk, meanwhile) -> None:
    desk.client(10, "resume", thread := conversation(desk))
    sessions.live()
    desk.close(10)
    if meanwhile == "another tab":
        desk.client(11, "--no-daemon")
    elif meanwhile == "a Claude session":
        names.reserve("claude", os.getpid(), "api2")
    sessions.live()
    assert record_of(thread).lost_at
    assert names.ended() == []


@pytest.mark.parametrize("fault", ["state", "process"])
def test_an_end_that_cannot_be_noted_hides_no_session(desk, monkeypatch, fault) -> None:
    def full(*args: object, **kwargs: object) -> None:
        raise OSError("disk full")

    desk.client(10, "resume", conversation(desk))
    desk.client(11, "resume", conversation(desk))
    sessions.live()
    desk.close(10)
    if fault == "state":
        monkeypatch.setattr(registry.state, "update", full)
    else:
        monkeypatch.setattr(runs, "settle_later", full)
    assert [s.name for s in sessions.live()] == ["api2"]


def test_an_end_that_cannot_be_noted_yet_is_by_the_next_look(desk, monkeypatch) -> None:
    first, second = conversation(desk), conversation(desk)
    desk.client(10, "resume", first)
    desk.client(11, "resume", second)
    sessions.live()
    desk.close(10)
    desk.close(11)
    note = registry.note_gone

    def held(session_id: str, pid: int, start: str) -> bool:
        if pid == 10:
            raise OSError("held")
        return note(session_id, pid, start)

    with monkeypatch.context() as patch:
        patch.setattr(registry, "note_gone", held)
        sessions.live()
    assert record_of(first).lost_at is None
    assert record_of(second).lost_at
    sessions.live()
    assert record_of(first).lost_at


@pytest.mark.parametrize("args", [(), ("--no-daemon",)])
@pytest.mark.parametrize("ended", [True, False])
def test_a_crash_is_one_batch_whatever_the_daemon_wrote_since(
    desk, capsys, args, ended
) -> None:
    crashed = time.time() - 300
    claude("one", desk.repo)
    if ended:
        registry._update(
            "one",
            lambda r: registry.replace(
                r,
                started_at=crashed - 600,
                ended_at=crashed,
                end_reason=registry.SIGNALLED,
            ),
        )
    (registry.state_dir() / "lost.lock").touch()
    desk.client(10, *args, "resume", thread := conversation(desk))
    [rollout] = desk.home.rglob(f"*{thread}*")
    written = crashed if args else time.time() - 5
    os.utime(rollout, (written, written))
    sessions.live()
    registry._update(
        f"codex_{thread}",
        lambda r: registry.replace(
            r, started_at=crashed - 600, transcript_path=str(rollout)
        ),
    )
    desk.crash()
    main(["restore", "--dry-run"])
    out = capsys.readouterr().out
    assert "--resume one" in out
    assert thread in out


@pytest.mark.parametrize(
    ("lived_on", "with_that_end"),
    [
        ("the codex", False),
        ("a claude lost", False),
        ("a claude quit since", False),
        ("a command quit since", False),
        ("nothing", True),
        ("a claude lost moments after", True),
        ("a claude of another terminal", True),
    ],
)
def test_a_tab_closed_long_before_the_crash_does_not_date_it(
    desk, monkeypatch, lived_on, with_that_end
) -> None:
    monkeypatch.setattr(procs, "boot_time", lambda: None)
    closed_at = time.time() - 3600

    def change(key: str, **values: object) -> None:
        registry._update(key, lambda r: registry.replace(r, **values))

    claude("closed", desk.repo)
    (registry.state_dir() / "lost.lock").touch()
    change(
        "closed",
        started_at=closed_at - 900,
        ended_at=closed_at,
        end_reason=registry.SIGNALLED,
    )
    if lived_on.startswith("a claude"):
        claude("other", desk.repo)
    if lived_on == "a claude lost":
        (transcript := desk.repo / "other.jsonl").touch()
        change("other", started_at=closed_at - 900, transcript_path=str(transcript))
    if lived_on == "a claude lost moments after":
        change("other", started_at=closed_at + 5)
    if lived_on == "a claude quit since":
        change("other", ended_at=time.time() - 30, end_reason="prompt_input_exit")
    if lived_on == "a claude of another terminal":
        change("other", terminal_pid=GHOSTTY + 1)
    if lived_on == "a command quit since":
        runs.end(launched("command", "make").run_id, registry.CLOSED)
    desk.client(10, "resume", thread := conversation(desk))
    sessions.live()
    started_at = closed_at + (600 if lived_on == "the codex" else -600)
    [rollout] = desk.home.rglob(f"*{thread}*")
    change(f"codex_{thread}", started_at=started_at, transcript_path=str(rollout))
    desk.crash()
    restore.date_lost()
    lost_at = record_of(thread).lost_at
    assert lost_at is not None
    assert (lost_at == closed_at) == with_that_end
    assert with_that_end or time.time() - lost_at < 120


def test_a_look_after_a_crash_leaves_its_date_to_the_batch(desk) -> None:
    desk.client(10, "resume", thread := conversation(desk))
    sessions.live()
    desk.crash()
    sessions.live()
    assert record_of(thread).lost_at is None


@pytest.mark.parametrize(("min_age", "reason"), [(0, registry.TAB_CLOSED), (10, None)])
def test_a_tab_no_look_saw_go_is_closed_once_its_terminal_outlives_it(
    desk, min_age, reason
) -> None:
    desk.client(10, "resume", thread := conversation(desk))
    sessions.live()
    desk.close(10)
    names.record([], forget=names.ended())
    before = time.time()
    restore.settle(min_age)
    record = record_of(thread)
    assert record.end_reason == reason
    assert (record.lost_at or 0) >= before


@pytest.mark.parametrize("kind", ["codex", "command"])
@pytest.mark.parametrize(
    ("reason", "closed"),
    [
        (runs.EXITED, True),
        (registry.CLOSED, True),
        (registry.TAB_CLOSED, True),
        (runs.INTERRUPTED, False),
        (None, False),
    ],
)
def test_a_codex_its_launcher_saw_quit_was_not_interrupted(
    desk, capsys, kind, reason, closed
) -> None:
    run = launched(kind)
    desk.client(10, "resume", thread := conversation(desk))
    sessions.live()
    if reason:
        runs.end(run.run_id, reason)
    desk.crash()
    main(["restore", "--dry-run"])
    assert (thread in capsys.readouterr().out) != closed
    main(["restore", "--closed", "--dry-run"])
    assert (thread in capsys.readouterr().out) == closed


def test_a_conversation_reopened_since_its_launcher_ended_was_interrupted(
    desk, capsys
) -> None:
    run = launched("codex")
    runs.update(run.run_id, lambda r: setattr(r, "ended_at", time.time() - 80) or True)
    runs.update(run.run_id, lambda r: setattr(r, "end_reason", runs.EXITED) or True)
    desk.client(10, "resume", thread := conversation(desk))
    sessions.live()
    desk.crash()
    main(["restore", "--dry-run"])
    assert thread in capsys.readouterr().out


def test_a_conversation_the_daemon_still_holds_is_reopened(
    desk,
    daemon,  # noqa: F811
    capsys,
) -> None:
    thread = daemon.thread(desk.repo, created_at=time.time() - 58)
    conversation_file = desk.home / f"sessions/2026/12/16/rollout-now-{thread}.jsonl"
    conversation_file.parent.mkdir(parents=True)
    meta = {"type": "session_meta", "payload": {"id": thread}}
    conversation_file.write_text(json.dumps(meta) + "\n")
    desk.client(10)
    sessions.live()
    assert record_of(thread).shared
    desk.crash()
    desk.reboot("t2")
    assert main(["restore", "--target", "new-window"]) == 0
    [[tab]] = desk.restored()
    assert tab.session_id == f"codex_{thread}"


@pytest.mark.parametrize("args", [("resume",), ("--no-daemon", "resume")])
def test_a_conversation_open_in_another_tab_is_not_opened_again(
    desk, capsys, args
) -> None:
    desk.client(10, "resume", thread := conversation(desk))
    sessions.live()
    desk.crash()
    desk.reboot("t2")
    desk.client(20, *args, thread)
    assert main(["restore", "--target", "new-window"]) == 0
    assert desk.opened == []


def test_two_tabs_on_one_conversation_come_back_as_one(desk, capsys) -> None:
    thread = conversation(desk)
    desk.client(10, "resume", thread)
    desk.client(11, "resume", thread)
    sessions.live()
    sessions.live()
    assert [r.session_id for r in registry.all_records()] == [f"codex_{thread}"]
    desk.crash()
    main(["restore", "--dry-run"])
    assert capsys.readouterr().out.count(f"resume {thread}") == 1


@pytest.mark.parametrize("empty", ["unknown", "no turn"])
@pytest.mark.parametrize(
    ("options", "good_back", "empty_named"),
    [([], True, False), (["--all"], True, True), (["api2"], False, True)],
)
def test_an_empty_codex_closed_last_does_not_hide_the_tab_closed_before(
    desk, capsys, empty, options, good_back, empty_named
) -> None:
    good, bare = conversation(desk), conversation(desk, turn=False)
    desk.client(10, "resume", good)
    desk.client(11, *(["resume", bare] if empty == "no turn" else []))
    sessions.live()
    desk.close(10)
    desk.close(11)
    sessions.live()
    registry._update(
        f"codex_{good}",
        lambda r: registry.replace(
            r, ended_at=time.time() - 600, end_reason=registry.TAB_CLOSED
        ),
    )
    main(["restore", "--closed", "--dry-run", *options])
    output = capsys.readouterr()
    assert (good in output.out) == good_back
    assert ("skipped api2" in output.err) == empty_named


def test_an_empty_codex_alone_closed_is_named(desk, capsys) -> None:
    desk.client(10)
    sessions.live()
    desk.close(10)
    main(["restore", "--closed", "--dry-run"])
    assert "skipped api " in capsys.readouterr().err


# Resuming


def test_the_daemon_is_started_once_per_codex_home(desk) -> None:
    for pid in (10, 11):
        desk.client(pid, "resume", conversation(desk))
    desk.client(12, "--no-daemon", "resume", conversation(desk))
    sessions.live()
    desk.crash()
    main(["restore", "--dry-run"])
    assert desk.daemons == []
    main(["restore", "--target", "new-window"])
    assert desk.daemons == [str(desk.home)]


def test_the_daemon_started_has_the_settings_but_not_the_session(
    desk, monkeypatch
) -> None:
    kept = {"CODEX_CA_CERTIFICATE": "/ca", "CODEX_SQLITE_HOME": "/db", "LANG": "C"}
    own = ("CLAUDECODE", "CODEX_THREAD_ID", "CODEX_SANDBOX", "GHOSTTY_SURFACE_ID")
    for key, value in {**kept, **dict.fromkeys((*own, "CC_TTY_RUN_ID"), "x")}.items():
        monkeypatch.setenv(key, value)
    desk.client(10, "resume", conversation(desk))
    sessions.live()
    desk.crash()
    main(["restore", "--target", "new-window"])
    assert kept.items() <= desk.daemon_env.items()
    assert not desk.daemon_env.keys() & {*own, "CC_TTY_RUN_ID"}


def test_without_a_daemon_to_start_the_tab_runs_alone(desk, capsys) -> None:
    desk.client(10, "resume", thread := conversation(desk))
    sessions.live()
    desk.crash()
    desk.daemon_starts = False
    assert main(["restore", "--target", "new-window"]) == 0
    [[tab]] = desk.restored()
    assert shlex.split(tab.command)[1:] == ["--no-daemon", "resume", thread]
    err = capsys.readouterr().err
    assert f"api (codex_{thread})" in err
    assert "--no-daemon" in err


def test_the_printed_command_starts_the_daemon_first(desk, capsys) -> None:
    desk.client(10, "resume", thread := conversation(desk))
    sessions.live()
    desk.crash()
    main(["restore", "--target", "print"])
    steps = capsys.readouterr().out.strip().split(" && ")
    assert steps[0] == f"cd {desk.repo}"
    assert steps[1].endswith("codex app-server daemon start >/dev/null")
    assert shlex.split(steps[2])[2:] == [*naming.ATTACHED, "resume", thread]
    assert all(s.startswith(f"CODEX_HOME={desk.home} ") for s in steps[1:])


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("unknown", "its Codex conversation was never known"),
        ("no turn", "conversation, or its file is not in"),
        ("gone", "no matching file of its Codex conversation"),
    ],
)
def test_a_tab_that_cannot_come_back_is_named_with_the_reason(
    desk, capsys, case, reason
) -> None:
    good = conversation(desk)
    desk.client(10, "--no-daemon", "resume", good)
    bad = conversation(desk, turn=case == "gone")
    desk.client(11, "--no-daemon", *([] if case == "unknown" else ["resume", bad]))
    sessions.live()
    if case == "gone":
        registry._update(
            f"codex_{bad}",
            lambda r: registry.replace(
                r, transcript_path=str(next(desk.home.rglob(f"*{bad}*")))
            ),
        )
        next(desk.home.rglob(f"*{bad}*")).unlink()
    desk.crash()
    assert main(["restore", "--dry-run"]) == 0
    output = capsys.readouterr()
    assert [
        line for line in output.err.splitlines() if "api2" in line and reason in line
    ]
    assert good in output.out
    assert len(output.out.splitlines()) == 1


@pytest.mark.parametrize("case", ["unknown", "no turn"])
def test_a_command_whose_codex_has_nothing_to_resume_runs_again(
    desk, capsys, case
) -> None:
    launched("command", "codex --no-daemon")
    thread = conversation(desk, turn=False)
    desk.client(10, "--no-daemon", *(["resume", thread] if case == "no turn" else []))
    sessions.live()
    desk.crash()
    main(["restore", "--dry-run"])
    output = capsys.readouterr()
    assert "codex --no-daemon" in output.out
    assert len(output.out.splitlines()) == 1
    assert output.err == ""


@pytest.mark.parametrize("bound", [True, False])
@pytest.mark.parametrize(
    ("left", "comes_back"), [(60, "./dev.sh"), (3, None), (None, "resume")]
)
def test_a_command_comes_back_once_the_codex_it_ran_was_left(
    desk, capsys, left, comes_back, bound
) -> None:
    run = launched("command", "./dev.sh")
    desk.client(10, "resume", thread := conversation(desk))
    sessions.live()
    if bound:
        runs.bind_command(runs.get(run.run_id), f"codex_{thread}")
    if left:
        desk.close(10)
        registry._update(
            f"codex_{thread}",
            lambda r: registry.replace(
                r, ended_at=time.time() - left, end_reason=registry.TAB_CLOSED
            ),
        )
    desk.crash()
    runs.end(run.run_id, runs.INTERRUPTED)
    main(["restore", "--dry-run"])
    out = capsys.readouterr().out
    assert ("./dev.sh" in out) == (comes_back == "./dev.sh")
    assert (thread in out) == (comes_back == "resume")


@pytest.mark.parametrize("ids", ["command", "conversation", "all"])
def test_a_codex_left_before_its_command_closed_is_a_choice_of_its_own(
    desk, capsys, ids
) -> None:
    run = launched("command", "./dev.sh")
    desk.client(10, "resume", thread := conversation(desk))
    sessions.live()
    desk.close(10)
    registry._update(
        f"codex_{thread}",
        lambda r: registry.replace(
            r, ended_at=time.time() - 60, end_reason=registry.TAB_CLOSED
        ),
    )
    runs.end(run.run_id, registry.CLOSED)
    chosen = {"command": run.key, "conversation": f"codex_{thread}", "all": "--all"}
    main(["restore", "--closed", "--dry-run", chosen[ids]])
    out = capsys.readouterr().out
    assert ("./dev.sh" in out) == (ids != "conversation")
    assert (thread in out) == (ids != "command")


def test_a_command_closed_with_its_codex_is_offered_as_the_conversation(
    desk, capsys
) -> None:
    run = launched("command", "./dev.sh")
    desk.client(10, "resume", thread := conversation(desk))
    sessions.live()
    desk.close(10)
    runs.end(run.run_id, registry.CLOSED)
    main(["restore", "--closed", "--dry-run"])
    out = capsys.readouterr().out
    assert thread in out
    assert "./dev.sh" not in out


# Names


def test_each_comes_back_under_the_name_it_had(desk, isolated_home) -> None:
    claude("one", desk.repo)
    api, web = conversation(desk), conversation(desk)
    titled(isolated_home, (web, "my own name"))
    desk.client(10, "--no-daemon", "resume", api)
    desk.client(11, "--no-daemon", "resume", web)
    sessions.live()
    desk.crash()
    main(["restore", "--target", "new-window"])
    [tabs] = desk.restored()
    assert {t.session_id: t.name for t in tabs if t.kind == "codex"} == {
        f"codex_{api}": "api",
        f"codex_{web}": "my own name",
    }


@pytest.mark.parametrize(
    ("had", "comes_back"), [("api", "api2"), ("chosen", "chosen"), (None, "api2")]
)
def test_a_name_taken_since_is_numbered_unless_the_users(desk, had, comes_back) -> None:
    candidate = restore.Candidate(
        "codex_x", str(desk.repo), None, 0.0, title=had, agent="codex"
    )
    from cc_tty.commands import restore as command

    command._name_codex([candidate], ["api", "chosen"])
    assert candidate.title == comes_back


def test_a_nameless_one_takes_no_name_another_restored_has(desk) -> None:
    from cc_tty.commands import restore as command

    def candidate(key: str, title: str | None, agent: agents.Agent = "codex"):
        return restore.Candidate(
            key, str(desk.repo), None, 0.0, title=title, agent=agent
        )

    chosen = [
        candidate("c", "api", "claude"),
        candidate("codex_x", None),
        candidate("codex_y", "api2"),
        candidate("codex_z", None),
    ]
    command._name_codex(chosen, [])
    assert [c.title for c in chosen] == ["api", "api3", "api2", "api4"]


def test_a_nameless_tab_running_does_not_wait_for_the_lock_of_the_restore(
    desk, monkeypatch
) -> None:
    held = []

    @contextmanager
    def lock() -> Iterator[None]:
        assert not held, "taken twice"
        held.append(1)
        yield
        held.pop()

    monkeypatch.setattr(names, "allocation_lock", lock)
    desk.client(10, "--no-daemon", "resume", conversation(desk))
    sessions.live()
    desk.crash()
    desk.reboot("t2")
    start = naming.start_daemon

    def meanwhile(*args: object) -> None:
        start(*args)
        desk.client(30, "--no-daemon")

    monkeypatch.setattr(naming, "start_daemon", meanwhile)
    registry._update(
        registry.all_records()[0].session_id,
        lambda r: registry.replace(r, shared=True),
    )
    assert main(["restore", "--target", "new-window"]) == 0
    [[tab]] = desk.restored()
    assert tab.name == "api2"


# Windows and order


def test_windows_and_order_come_back_with_both_agents(desk) -> None:
    web = desk.repo.parent / "web"
    (web / ".git").mkdir(parents=True)
    claude("one", desk.repo)
    claude("two", web)
    a, b = conversation(desk), conversation(desk)
    desk.client(10, "resume", a)
    desk.client(11, "--no-daemon", "resume", b, cwd=web)
    live = [
        *sessions.live(),
        sessions.Session("one", 1, str(desk.repo), "cl", None, None, None, None),
        sessions.Session("two", 2, str(web), "cl2", None, None, None, None),
    ]
    layout.record([["✳ cl2", "api"], ["⠋ web", "✳ cl"]], live)
    desk.crash()
    desk.reboot("t2")
    assert main(["restore", "--target", "new-window"]) == 0
    assert [[t.session_id for t in w] for w in desk.restored()] == [
        ["two", f"codex_{a}"],
        [f"codex_{b}", "one"],
    ]


def test_a_snapshot_taken_before_the_conversation_was_known_places_it(desk) -> None:
    claude("one", desk.repo)
    desk.client(10, "--no-daemon")
    live = [
        *sessions.live(),
        sessions.Session("one", 1, str(desk.repo), "cl", None, None, None, None),
    ]
    layout.record([["api"], ["✳ cl"]], live)
    desk.client(10, "--no-daemon", "resume", thread := conversation(desk))
    sessions.live()
    desk.crash()
    main(["restore", "--target", "new-window"])
    assert [[t.session_id for t in w] for w in desk.restored()] == [
        [f"codex_{thread}"],
        ["one"],
    ]


def _codex(key: str, name: str | None, project: str, items=None) -> sessions.Session:
    return sessions.Session(
        key, 1, "/api", name, None, None, "/api", None,
        agent="codex", shows=codex_title.expected(items, name, project),
    )  # fmt: skip


def _claude(key: str, name: str) -> sessions.Session:
    return sessions.Session(key, 1, "/api", name, None, None, "/api", None)


@pytest.mark.parametrize("codex", ["api", "⠹ api", "🔔 api"])
def test_a_project_both_agents_show_gives_each_its_place(codex) -> None:
    live = [_claude("cl", "api"), _codex("cx", None, "api")]
    assert layout.match([["✳ api"], [codex]], live) == [["cl"], ["cx"]]
    assert layout.match([[codex, "◐ api"]], live) == [["cx", "cl"]]


@pytest.mark.parametrize(
    ("titles", "found"),
    [
        (["api2 | api", "⠙ do a thing | api"], ["named", "bare"]),
        (["api"], ["bare"]),
        (["api", "api"], []),
        (["✳ else | api"], []),
        (["▶ api"], []),
    ],
)
def test_a_codex_title_finds_its_tab_or_none(titles, found) -> None:
    live = [_codex("named", "api2", "api"), _codex("bare", None, "api")]
    assert layout.match([titles], live) == ([found] if found else [])


def test_a_conversation_named_after_its_project_is_told_from_a_nameless_one() -> None:
    live = [_codex("named", "api", "api"), _codex("bare", None, "api")]
    assert layout.match([["api | api", "api"]], live) == [["named", "bare"]]


@pytest.mark.parametrize("title", ["✳ api", "api"])
def test_a_name_no_codex_title_shows_is_no_tab_of_its(title) -> None:
    codex_tab = _codex("cx", "api", "web", ["project"])
    assert layout.match([[title]], [codex_tab]) == []
    shell = layout.match([["api", "web"]], [codex_tab, _claude("cl", "api")])
    assert shell == [["cx"]]


def test_two_codex_tabs_showing_one_title_are_left_out() -> None:
    live = [_codex("a", None, "api"), _codex("b", None, "api"), _claude("cl", "api")]
    assert layout.match([["api", "⠋ api", "✳ api"]], live) == [["cl"]]


@pytest.mark.parametrize(
    ("items", "name", "title", "matches"),
    [
        (["thread-name"], "api2", "api2", True),
        (["spinner", "thread-name"], "api2", "⠧ api2", True),
        (["thread-name"], "n" * 60, "n" * 45 + "...", True),
        (["project"], "api2", "p" * 21 + "...", True),
        (["project", "model"], "api2", "p" * 21 + "... | gpt", True),
        (["project"], "api2", "p" * 21 + "... | gpt", False),
        (["model"], "api2", "gpt", False),
        ([], "api2", "", False),
        (["thread-name"], "a | b", "⠧ a | b", True),
        (["thread-name"], "a | b", "a", False),
        (["project", "thread-name"], "a | b", "p" * 21 + "... | a | b", True),
        (["thread-name"], "a | " + "b" * 60, "a | " + "b" * 41 + "...", True),
        (None, "api2", f"[ ! ] Action Required | api2 | {'p' * 21}...", True),
    ],
)
def test_what_codex_writes_for_its_configuration(items, name, title, matches) -> None:
    assert codex_title.expected(items, name, "p" * 30).matches(title) is matches


@pytest.mark.parametrize(
    ("directory", "name"),
    [("api/sub", "api"), ("wt-x", "wt-x"), ("plain", "plain")],
)
def test_the_project_codex_shows(isolated_home, directory, name) -> None:
    (isolated_home / "api/.git/worktrees/x").mkdir(parents=True)
    for folder in ("api/sub", "wt-x", "plain"):
        (isolated_home / folder).mkdir()
    link = isolated_home / "api/.git/worktrees/x"
    (isolated_home / "wt-x/.git").write_text(f"gitdir: {link}\n")
    assert repos.tree_name(isolated_home / directory) == name


@pytest.mark.parametrize("day", ["the day it started", "another"])
def test_a_compressed_conversation_comes_back(desk, capsys, day) -> None:
    now = int(time.time() * 1000)
    thread = str(UUID(int=now << 80 | 7 << 76 | 2 << 62 | 5))
    folder = f"{datetime.now():%Y/%m/%d}" if day != "another" else "2020/01/01"
    file = desk.home / f"sessions/{folder}/rollout-now-{thread}.jsonl.zst"
    file.parent.mkdir(parents=True)
    file.write_bytes(b"\x28\xb5\x2f\xfd")
    desk.client(10, "--no-daemon", "resume", thread)
    sessions.live()
    assert bool(record_of(thread).transcript_path) == (day != "another")
    desk.crash()
    main(["restore", "--dry-run"])
    assert f"resume {thread}" in capsys.readouterr().out


def test_a_tab_cc_tty_opened_is_not_reported_when_its_conversation_is_known(
    desk, capsys
) -> None:
    launched("codex")
    desk.client(10, "resume", thread := conversation(desk))
    sessions.live()
    desk.crash()
    main(["restore", "--dry-run"])
    output = capsys.readouterr()
    assert thread in output.out
    assert "skipped" not in output.err


# With the commands, the band and the hand-overs


@pytest.mark.parametrize(
    "args",
    [
        ("--no-daemon",),
        ("-c", "model=x"),
        ("--profile", "lab"),
        ("--dangerously-bypass-hook-trust",),
    ],
)
def test_the_hooks_of_a_codex_on_its_own_server_tell_its_conversation(
    desk, monkeypatch, args
) -> None:
    parent = (10, "start 10", list(args))
    monkeypatch.setattr(procs, "_codex_parent", lambda: parent)
    monkeypatch.setenv("GHOSTTY_SURFACE_ID", "0x10")
    monkeypatch.setenv("TERM_PROGRAM", "ghostty")
    monkeypatch.setenv("CODEX_HOME", str(desk.home))
    desk.client(10, *args)
    [before] = sessions.live()
    assert before.session_id.startswith(agents.CODEX_TAB_PREFIX)
    thread = conversation(desk)
    for event in ("SessionStart", "UserPromptSubmit"):
        payload = {"hook_event_name": event, "session_id": thread, "turn_id": "one"}
        codex.record({**payload, "cwd": str(desk.repo), "source": "startup"})
    assert [s.session_id for s in sessions.live()] == [f"codex_{thread}"]
    assert attention.all_recorded()[f"codex_{thread}"].state == "working"
    desk.crash()
    desk.reboot("t2")
    main(["restore", "--target", "new-window"])
    [[tab]] = desk.restored()
    assert tab.session_id == f"codex_{thread}"


@pytest.mark.parametrize("args", [(), ("--no-daemon",), ("-c", "model=x")])
@pytest.mark.parametrize("crash_after", ["at once", "a look"])
def test_a_tab_closed_by_command_stays_closed(desk, capsys, args, crash_after) -> None:
    closed, kept = conversation(desk), conversation(desk)
    desk.client(10, *args, "resume", closed)
    desk.client(11, "resume", kept)
    assert main(["close", "api"]) == 0
    if crash_after == "a look":
        sessions.live()
    desk.crash()
    capsys.readouterr()
    main(["restore", "--all", "--dry-run"])
    out = capsys.readouterr().out
    assert closed not in out
    assert kept in out
    main(["restore", "--closed", "--dry-run"])
    [line] = capsys.readouterr().out.splitlines()
    assert closed in line
    assert ("--no-daemon" in line) == bool(args)
    assert record_of(closed).name == "api"


def test_a_tab_closed_once_untied_leaves_its_conversation_closed(desk, capsys) -> None:
    desk.client(10, "resume", thread := conversation(desk))
    desk.client(11, "resume", kept := conversation(desk))
    sessions.live()
    desk.unverified(10)
    [untied] = [s for s in sessions.live() if s.pid == 10]
    assert untied.session_id.startswith(agents.CODEX_TAB_PREFIX)
    assert main(["close", untied.session_id]) == 0
    desk.crash()
    capsys.readouterr()
    main(["restore", "--all", "--dry-run"])
    output = capsys.readouterr()
    assert thread not in output.out
    assert kept in output.out
    main(["restore", "--closed", "--all", "--dry-run"])
    output = capsys.readouterr()
    assert thread in output.out
    assert "skipped" not in output.err


def test_a_tab_cc_tty_opened_is_closed_whatever_it_shows(
    desk, monkeypatch, capsys
) -> None:
    """Its launcher records a signal as it is closed, for a crash is told so."""
    run, other = launched("codex"), launched("codex")
    for record, pid in ((run, 110), (other, 111)):
        record.pid, record.proc_start = pid, f"start {pid}"
        record.save()
    monkeypatch.setattr(procs, "tab_processes", lambda pid: [pid + 100, pid])
    desk.client(110)
    desk.client(111)
    desk.client(10)
    [listed] = [s for s in sessions.live() if s.pid == 10]
    assert main(["close", listed.session_id]) == 0
    ends = {r.run_id: r.end_reason for r in runs.all_records()}
    assert ends == {run.run_id: registry.CLOSED, other.run_id: None}


def test_one_of_two_tabs_on_a_conversation_closed_leaves_it_to_the_other(
    desk, capsys
) -> None:
    thread = conversation(desk)
    desk.client(10, "resume", thread)
    desk.client(11, "resume", thread)
    first = min(sessions.live(), key=lambda s: s.pid)
    assert main(["close", first.session_id]) == 0
    desk.crash()
    capsys.readouterr()
    main(["restore", "--dry-run"])
    [line] = capsys.readouterr().out.splitlines()
    assert thread in line


def test_a_first_turn_handed_over_is_resumed_after_a_crash(
    desk,
    daemon,  # noqa: F811
    capsys,
) -> None:
    thread = daemon.thread(desk.repo, status={"type": "idle"})
    daemon.results["turn/start"] = {"turn": {"id": "one"}}
    desk.client(10, "resume", thread)
    sessions.live()
    assert main(["start-turn", f"codex_{thread}", "--prompt=fix"]) == 0
    conversation(desk, thread=thread)
    desk.crash()
    capsys.readouterr()
    main(["restore", "--dry-run"])
    assert thread in capsys.readouterr().out


@pytest.mark.parametrize("args", [(), ("-c", "model=x")])
def test_only_a_tab_of_the_daemon_takes_a_task(
    desk,
    daemon,  # noqa: F811
    capsys,
    args,
) -> None:
    thread = daemon.thread(desk.repo, status={"type": "idle"})
    desk.client(10, *args, "resume", thread)
    main(["route", str(desk.repo)])
    found = json.loads(capsys.readouterr().out)
    assert [s["session_id"] for s in found["sessions"]] == (
        [] if args else [f"codex_{thread}"]
    )
    assert found["codex_open"] == bool(args)


def test_a_tab_gone_to_a_new_conversation_comes_back_on_the_one_it_goes_by(
    desk,
    daemon,  # noqa: F811
    presence,  # noqa: F811
    capsys,
) -> None:
    thread = daemon.thread(desk.repo, status={"type": "idle"})
    conversation(desk, thread=thread)
    desk.client(10, "resume", thread)
    sessions.live()
    presence(desk.repo, thread, 5)
    presence(desk.repo, daemon.thread(desk.repo), 1)
    main(["route", str(desk.repo)])
    assert json.loads(capsys.readouterr().out)["codex_open"]
    sessions.live()
    desk.crash()
    main(["restore", "--dry-run"])
    [line] = capsys.readouterr().out.splitlines()
    assert thread in line


def test_a_turn_done_before_the_crash_waits_for_no_visit_once_restored(
    desk,
    hooks,  # noqa: F811
) -> None:
    desk.client(10, "resume", thread := conversation(desk))
    sessions.live()
    for event in ("UserPromptSubmit", "Stop"):
        hooks(event, thread, at=time.time() - 30)
    assert roster.queue(sessions.live(), attention.all_recorded())
    desk.crash()
    desk.reboot("t2")
    main(["restore", "--target", "new-window"])
    desk.client(6000, "resume", thread)
    sessions.live()
    seen = attention.all_recorded()[f"codex_{thread}"]
    assert not roster.queue(sessions.live(), attention.all_recorded())
    assert seen.served
