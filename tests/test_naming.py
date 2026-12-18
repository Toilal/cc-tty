from __future__ import annotations

import os
import subprocess
import sys

import pytest

from cc_tty import delegate, runs
from cc_tty.commands.codex_shell import SCRIPT
from tests.test_commands import FAKE_SERVER
from tests.test_runs import _exec_run


@pytest.mark.spawns
def test_timeout_stops_at_known_thread(isolated_home, monkeypatch):
    binary = isolated_home / "codex"
    binary.write_text(
        f"#!{sys.executable}\nimport json,sys,time\n"
        + FAKE_SERVER.replace(
            "        if 'id'",
            "        if msg.get('id') == 3: time.sleep(20)\n        if 'id'",
        )
    )
    binary.chmod(0o700)
    record = runs.create(
        "codex",
        isolated_home,
        f"{binary} --no-daemon",
        "api",
        prompt="private-prompt-203",
        config_dir="/custom home",
    )
    command = _exec_run(record.run_id)
    command[-1] = command[-1].replace(
        "from cc_tty.cli",
        "from cc_tty import naming; naming.TIMEOUT=1; from cc_tty.cli",
    )
    result = subprocess.run(command, capture_output=True, timeout=6)
    assert result.returncode == 1
    assert b"timed out" in result.stderr
    assert b"resume 00000000-0000-0000-0000-000000000001" in result.stderr
    assert b"private-prompt-203" not in result.stderr
    assert b"env 'CODEX_HOME=/custom home' " + os.fsencode(binary) in result.stderr
    assert (
        b"already been used"
        in subprocess.run(command, capture_output=True, timeout=4).stderr
    )
    assert (isolated_home / "rpc").read_text().count("thread/start") == 1
    assert record.reload().end_reason == runs.FAILED
    assert "api" not in delegate.taken_names([])


@pytest.mark.spawns
@pytest.mark.parametrize(
    "args", [[], ["--no-daemon"], ["exec", "space here"], ["resume"], ["--version"]]
)
def test_shell_forwarding(isolated_home, args):
    binary = isolated_home / "codex"
    binary.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\nexit 31\n')
    binary.chmod(0o700)
    for call in ("codex", "command codex", "unset -f codex; codex"):
        result = subprocess.run(
            ["/bin/bash", "-c", SCRIPT + "\n" + call + ' "$@"', "shell", *args],
            env={"PATH": str(isolated_home), "TERM_PROGRAM": "ghostty"},
            capture_output=True,
            text=True,
        )
        assert result.returncode == 31
        assert result.stdout == "\n".join(args) + "\n"


def test_pending_and_live_reservations(isolated_home):
    base = isolated_home.name
    first = runs.create("claude", isolated_home, "claude", base)
    other = runs.create("codex", isolated_home, "codex", base + "2")
    other.pid = os.getpid()
    other.save()
    assert delegate.session_name_for(isolated_home, live=[]) == base + "3"
    runs.mark_closed(first)
    assert delegate.session_name_for(isolated_home, live=[]) == base
    assert other.reload().name == base + "2"
    other.proc_start = "stale"
    other.save()
    assert other.name not in delegate.taken_names([])


@pytest.mark.parametrize("direct", [True, False])
@pytest.mark.parametrize("known", [True, False])
def test_recovery_shell(isolated_home, monkeypatch, direct, known):
    from types import SimpleNamespace

    from cc_tty.commands import exec_run

    tab = runs.create("codex", isolated_home, "codex --no-daemon", "api")

    def fail(*args):
        raise OSError("resume UUID" if known else "launch manually")

    shells = []
    monkeypatch.setattr(exec_run.naming, "create", fail)
    monkeypatch.setattr(exec_run.signal, "signal", lambda *a: None)
    monkeypatch.setattr(exec_run.os, "execvp", lambda *a: shells.append(a))
    monkeypatch.setattr(exec_run.sys.stdin, "isatty", lambda: True)
    monkeypatch.chdir(isolated_home)
    assert exec_run.run(SimpleNamespace(run_id=tab.run_id, direct=direct)) == 1
    assert len(shells) == (0 if direct else 1)
    assert tab.reload().end_reason == runs.FAILED


@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize("prompt", ["private", None])
def test_named_preview(isolated_home, monkeypatch, capsys, batch, prompt):
    import json

    from cc_tty.cli import main

    (isolated_home / "codex").touch(mode=0o700)
    monkeypatch.setenv("PATH", str(isolated_home))
    if batch:
        plan = isolated_home / "tabs"
        plan.write_text(
            json.dumps([{"name": "web api", **({"prompt": prompt} if prompt else {})}])
        )
        args = ["open-tabs", str(plan)]
    else:
        args = [
            "open-tab",
            "--name",
            "web api",
            *(["--prompt", prompt] if prompt else []),
        ]
    assert main([*args, "--agent", "codex", "--dry-run"]) == 0
    out = capsys.readouterr().out
    for stage in (
        "app-server",
        "thread/start",
        "thread/name/set",
        "web api",
        "tui.terminal_title",
        "resume",
        "<UUID>",
    ):
        assert stage in out
    assert "private" not in out.replace(str(isolated_home), "")
    assert ("prompt omitted" in out) == bool(prompt)
    assert not runs.all_records()


@pytest.mark.parametrize(
    ("directory", "base"), [("api ", "api"), ("   ", "session"), ("api", "api")]
)
def test_allocate_displayed_name(isolated_home, directory, base, monkeypatch):
    from cc_tty.commands.open_tabs import build_plans

    repo = isolated_home / directory
    repo.mkdir()
    (isolated_home / "codex").touch(mode=0o700)
    monkeypatch.setenv("PATH", str(isolated_home))
    tabs = [{"dir": str(repo), "agent": "codex"}] * 2
    assert [plan.tab.name for plan in build_plans(tabs, save=False)] == [
        base,
        base + "2",
    ]
    tabs[0] = {**tabs[0], "name": base + " "}
    assert [plan.tab.name for plan in build_plans(tabs, save=True)] == [
        base,
        base + "2",
    ]
    assert delegate.session_name_for(repo, live=[]) == base + "3"


def test_expired_launch_readers(isolated_home, monkeypatch):
    import fcntl

    tab = runs.create("codex", isolated_home, "codex --no-daemon", "api")
    now = tab.created_at + 100
    monkeypatch.setattr(runs.time, "time", lambda: now)
    path = runs.runs_dir() / (tab.run_id + ".json")
    with path.open("rb") as reader:
        fcntl.flock(reader, fcntl.LOCK_EX)
        assert not tab.pending_launch()
    assert not tab.pending_launch()


def test_claim_and_expiry_are_serialized(isolated_home, monkeypatch):
    from types import SimpleNamespace

    from cc_tty import locks, registry
    from cc_tty.commands import exec_run

    tab = runs.create("codex", isolated_home, "codex --no-daemon", "api")
    original = runs.RunRecord.pending_launch

    def check_claim(record):
        valid = original(record)
        with (
            pytest.raises(locks.Held),
            locks.exclusive(registry.state_dir() / "claim.lock", 0),
        ):
            pass
        return valid

    def fail(*args):
        raise OSError("no helper")

    monkeypatch.setattr(runs.RunRecord, "pending_launch", check_claim)
    monkeypatch.setattr(exec_run.naming, "create", fail)
    monkeypatch.setattr(exec_run.signal, "signal", lambda *a: None)
    monkeypatch.chdir(isolated_home)
    assert exec_run.run(SimpleNamespace(run_id=tab.run_id, direct=True)) == 1
    assert tab.reload().end_reason == runs.FAILED


def test_slow_plan_handoff_uses_one_deadline(isolated_home, monkeypatch):
    tabs = [
        runs.create("codex", isolated_home, "codex --no-daemon", name)
        for name in ("api", "api2")
    ]
    with runs.hold_names(tabs):
        for tab in tabs:
            path = runs.runs_dir() / (tab.run_id + ".json")
            os.utime(path, (1, 1))
            tab.created_at = 1
    assert all(tab.pending_launch() for tab in tabs)
    now = runs.time.time() + 100
    monkeypatch.setattr(runs.time, "time", lambda: now)
    assert not any(tab.pending_launch() for tab in tabs)
    assert not list(runs.runs_dir().glob(".opening-*"))


@pytest.mark.parametrize(
    ("age", "held"), [(0, False), (89, False), (100, False), (100, True)]
)
def test_claim_contention(isolated_home, monkeypatch, age, held, fake_clock):
    from types import SimpleNamespace

    from cc_tty.commands import exec_run

    tab = runs.create("codex", isolated_home, "codex --no-daemon", "api")
    fake_clock.slept = age
    monkeypatch.setattr(runs, "time", fake_clock)
    calls = []

    def create(*args):
        calls.append("helper")
        raise OSError("no helper")

    monkeypatch.setattr(exec_run.naming, "create", create)
    monkeypatch.setattr(exec_run.signal, "signal", lambda *a: None)
    monkeypatch.chdir(isolated_home)
    # A slow independent plan owns the allocator for longer than the handoff.
    with runs.hold_names([tab] if held else []), delegate.allocation_lock():
        assert exec_run.run(SimpleNamespace(run_id=tab.run_id, direct=True)) == 1
    assert calls == (["helper"] if held or age < 90 else [])


def test_allocator_rechecks_expired_claim(isolated_home, monkeypatch, fake_clock):
    from contextlib import contextmanager

    tab = runs.create("codex", isolated_home, "codex --no-daemon", "api")
    original = delegate.claim_lock
    monkeypatch.setattr(runs, "time", fake_clock)
    fake_clock.slept = 100

    @contextmanager
    def after_claim():
        # The allocator read the expired snapshot while a launcher that had
        # claimed in time was still publishing its PID.
        with original():
            tab.pid = os.getpid()
            tab.save()
        with original():
            yield

    monkeypatch.setattr(delegate, "claim_lock", after_claim)
    assert delegate.taken_names([]) == ["api"]
