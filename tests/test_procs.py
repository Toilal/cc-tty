from __future__ import annotations

import json
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from cc_tty import procs
from cc_tty.commands import exec_run
from tests.conftest import FakePs

GHOSTTY = "/Applications/My Apps/Ghostty.app/Contents/MacOS/ghostty"
# `isolated_home` stubs it: its own tests need the real one.
boot_time = procs.boot_time


def test_one_ps_tells_a_process_with_spaces_in_its_path(fake_ps: FakePs) -> None:
    fake_ps.processes[42] = (1532, "01:02:03", GHOSTTY)

    found = procs.info(42)

    assert found == procs.ProcInfo(
        parent=1532, comm="ghostty", start="Wed Dec 2 11:26:49 2026"
    )
    assert found.started_at == pytest.approx(time.time() - 3723, abs=2)
    assert len(fake_ps.calls) == 1


def test_a_dead_pid_costs_one_ps(fake_ps: FakePs) -> None:
    assert procs.info(42) is None
    assert len(fake_ps.calls) == 1


def test_a_short_line_reads_as_no_process(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(procs, "LINUX", False)
    monkeypatch.setattr(procs, "_run_ps", lambda *args: "1532 00:03 Wed Dec 2")

    assert procs.info(42) is None


def test_an_unreadable_etime_leaves_the_start_unknown(fake_ps: FakePs) -> None:
    fake_ps.processes[42] = (1, "soon", "/bin/zsh")

    found = procs.info(42)

    assert found is not None
    assert found.comm == "zsh"
    assert found.started_at is None


@pytest.mark.parametrize(
    ("surface_id", "term_program", "inside"),
    [
        ("0x1a", "ghostty", True),
        ("0x1a", None, True),
        (None, "ghostty", True),
        ("0x1a", "vscode", False),
        ("0x1a", "tmux", False),
        (None, "Apple_Terminal", False),
        (None, None, False),
        ("", "", False),
    ],
)
def test_a_surface_or_ghostty_s_name_tells_a_ghostty_terminal_another_name_wins(
    surface_id: str | None, term_program: str | None, inside: bool
) -> None:
    assert procs.in_supported_terminal(surface_id, term_program) is inside


def test_ps_runs_in_the_c_locale(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = {}

    def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen.update(argv=argv, env=kwargs["env"])
        return subprocess.CompletedProcess(argv, 1, "", "")

    monkeypatch.setattr(procs.subprocess, "run", run)

    assert procs._ps(42, "ppid", "etime") is None
    assert seen["argv"] == ["ps", "-ww", "-p", "42", "-o", "ppid=,etime="]
    assert seen["env"]["LC_ALL"] == "C"


@pytest.mark.parametrize("snapshot", [False, True])
def test_every_ps_reading_a_start_time_is_asked_in_utc(
    monkeypatch: pytest.MonkeyPatch, snapshot: bool
) -> None:
    asked = []

    def run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        asked.append((argv, kwargs["env"].get("TZ")))
        return subprocess.CompletedProcess(argv, 1, "", "")

    monkeypatch.setattr(procs, "LINUX", False)
    monkeypatch.setattr(procs.subprocess, "run", run)
    monkeypatch.setenv("TZ", "CET-1")

    if snapshot:
        with procs.snapshot():
            procs.proc_start(42)
    else:
        procs.proc_start(42)
        procs.terminal_of(42)
        procs.is_alive(42, None)

    reading_a_start = [zone for argv, zone in asked if "lstart=" in argv[-1]]
    assert reading_a_start
    assert set(reading_a_start) == {"UTC"}


@pytest.fixture
def an_hour_ahead() -> Iterator[None]:
    """This process in a time zone an hour ahead of UTC."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("TZ", "CET-1")
        time.tzset()
        yield
    time.tzset()


def test_a_start_recorded_in_local_time_still_names_its_process(
    fake_ps: FakePs, an_hour_ahead: None
) -> None:
    fake_ps.processes[42] = (1, "05:00", "/bin/zsh")

    assert procs.proc_start(42) == "Wed Dec 2 11:26:49 2026"
    assert procs.is_alive(42, "Wed Dec 2 11:26:49 2026")
    assert procs.is_alive(42, "Wed Dec 2 12:26:49 2026")
    assert not procs.is_alive(42, "Wed Dec 2 10:26:49 2026")
    assert not procs.is_alive(42, "Wed Dec 2 12:26:50 2026")


def test_a_start_recorded_in_local_time_the_day_after_in_utc_names_its_process(
    fake_ps: FakePs, an_hour_ahead: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fake_ps, "LSTART", "Thu Dec 31 23:30:00 2026")
    fake_ps.processes[42] = (1, "05:00", "/bin/zsh")

    assert procs.is_alive(42, "Fri Jan 1 00:30:00 2027")


def test_on_linux_a_start_is_compared_as_it_is(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(procs, "LINUX", True)
    monkeypatch.setattr(
        procs, "_linux_info", lambda pid: procs.ProcInfo(1, "zsh", "Wed Dec 2")
    )

    assert procs.is_alive(42, "Wed Dec 2")
    assert not procs.is_alive(42, "Wed Dec 3")


@pytest.mark.parametrize(
    ("value", "seconds"),
    [
        ("00:05", 5),
        ("01:02:03", 3723),
        ("2-03:04:05", 183845),
        ("", None),
        ("5", None),
        ("1:2:3:4", None),
        ("2-03:04", None),
        ("x-01:02:03", None),
        ("ab:cd", None),
    ],
)
def test_etime(value: str, seconds: int | None) -> None:
    assert procs.etime_seconds(value) == seconds


def test_a_snapshot_answers_from_one_table(fake_ps: FakePs) -> None:
    fake_ps.processes[42] = (7, "00:03", GHOSTTY)
    fake_ps.processes[7] = (1, "2-03:04:05", "/sbin/launchd")

    with procs.snapshot():
        assert procs.info(42) == procs.ProcInfo(
            parent=7, comm="ghostty", start="Wed Dec 2 11:26:49 2026"
        )
        assert procs.info(7).comm == "launchd"
        assert procs.info(99) is None
        with procs.snapshot():
            assert procs.info(7) is not None

    assert fake_ps.calls == [("-axww", "-o", "pid=,ppid=,etime=,lstart=,comm=")]


def test_a_failed_table_falls_back_to_one_ps_per_pid(fake_ps: FakePs) -> None:
    fake_ps.processes[42] = (7, "00:03", GHOSTTY)
    fake_ps.table_fails = True

    with procs.snapshot():
        assert procs.info(42) is not None
        assert procs.info(99) is None

    assert len(fake_ps.calls) == 3


def test_an_unreadable_table_falls_back_too(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(procs, "LINUX", False)
    answers = {"-axww": "  PID COMMAND\n    1 launchd"}
    line = f"    1    00:03 {FakePs.LSTART} /sbin/launchd"
    monkeypatch.setattr(procs, "_run_ps", lambda *args: answers.get(args[0], line))

    with procs.snapshot():
        assert procs.info(42) is not None


def test_a_snapshot_forks_nothing_on_linux(monkeypatch: pytest.MonkeyPatch) -> None:
    shell = procs.ProcInfo(parent=1, comm="zsh", start="777")
    monkeypatch.setattr(procs, "LINUX", True)
    monkeypatch.setattr(procs, "_linux_info", {42: shell}.get)
    monkeypatch.setattr(procs, "_run_ps", lambda *args: pytest.fail("ps"))

    with procs.snapshot():
        assert procs.info(42) == shell


def _tab(fake_ps: FakePs, sessions: Path, index: int) -> int:
    """A tab `ghostty → launcher → shell → claude`; the launcher's pid."""
    launcher, shell, claude = 1000 + 10 * index, 1001 + 10 * index, 1002 + 10 * index
    fake_ps.processes[launcher] = (500, "05:00", "/usr/bin/python3")
    fake_ps.processes[shell] = (launcher, "05:00", "/bin/zsh")
    fake_ps.processes[claude] = (shell, "04:00", "/usr/local/bin/claude")
    entry = {"pid": claude, "sessionId": f"s{index}", "cwd": "/work/api"}
    (sessions / f"{claude}.json").write_text(json.dumps(entry))
    return launcher


@pytest.mark.parametrize("tabs", [1, 5])
def test_the_launcher_finds_its_session_with_one_ps(
    fake_ps: FakePs, isolated_home: Path, tabs: int
) -> None:
    fake_ps.processes[500] = (1, "1-00:00:00", GHOSTTY)
    sessions = isolated_home / ".claude" / "sessions"
    sessions.mkdir(parents=True)
    launchers = [_tab(fake_ps, sessions, i) for i in range(tabs)]

    found = exec_run._claude_session(launchers[-1])

    assert found is not None
    assert found.session_id == f"s{tabs - 1}"
    assert len(fake_ps.calls) == 1


# The same through `subprocess.run`, with the columns `tty_of` and `environ_var` ask.
@dataclass
class Proc:
    ppid: int
    comm: str
    lstart: str = "Wed Dec  2 11:26:49 2026"
    tty: str = "??"
    command: str = ""
    environment: str = ""


class RunPs:
    """`ps` as macOS answers it, for the processes of `table`."""

    def __init__(self, table: dict[int, Proc]) -> None:
        self.table = table
        self.calls: list[list[str]] = []

    def __call__(
        self, argv: list[str], **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append(argv)
        found = self.table.get(int(argv[argv.index("-p") + 1]))
        if found is None:
            return subprocess.CompletedProcess(argv, 1, "", "")
        if "-E" in argv:
            line = f"{found.command} {found.environment}".strip()
            return subprocess.CompletedProcess(argv, 0, f"{line}\n", "")
        columns = [c.rstrip("=") for c in argv[argv.index("-o") + 1].split(",")]
        if columns == ["ppid", "etime", "lstart", "comm"]:
            line = f"  {found.ppid}    00:05 {found.lstart}     {found.comm}"
            return subprocess.CompletedProcess(argv, 0, line + "\n", "")
        (column,) = columns
        return subprocess.CompletedProcess(argv, 0, f"  {getattr(found, column)}\n", "")


@pytest.fixture
def ps(monkeypatch: pytest.MonkeyPatch) -> RunPs:
    fake = RunPs(
        {
            400: Proc(300, "/usr/local/bin/node", tty="ttys003"),
            300: Proc(200, "/bin/zsh", tty="ttys003"),
            200: Proc(100, "claude", tty="ttys003"),
            100: Proc(1, "/Applications/Ghostty.app/Contents/MacOS/ghostty"),
            50: Proc(1, "/Applications/My App.app/Contents/MacOS/My Helper"),
        }
    )
    monkeypatch.setattr(procs, "LINUX", False)
    monkeypatch.setattr(procs.subprocess, "run", fake)
    return fake


def test_a_process_from_ps(ps: RunPs) -> None:
    found = procs.info(400)

    assert found == procs.ProcInfo(300, "node", "Wed Dec 2 11:26:49 2026")
    assert len(ps.calls) == 1
    assert all(call[:2] == ["ps", "-ww"] for call in ps.calls)


def test_a_command_name_with_spaces(ps: RunPs) -> None:
    found = procs.info(50)

    assert found is not None
    assert found.comm == "My Helper"


def test_a_process_ps_does_not_know(ps: RunPs) -> None:
    assert procs.info(999) is None
    assert not procs.is_alive(999, None)


def test_no_ps_at_all(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(argv: list[str], **kwargs: object) -> None:
        raise FileNotFoundError(argv[0])

    monkeypatch.setattr(procs, "LINUX", False)
    monkeypatch.setattr(procs.subprocess, "run", missing)

    assert procs.info(400) is None
    assert procs.tty_of(400) is None


def test_the_terminal_and_the_tab_of_a_process(ps: RunPs) -> None:
    assert procs.terminal_of(400) == (100, "Wed Dec 2 11:26:49 2026")
    assert procs.tab_processes(400) == [300, 200]
    assert procs.terminal_of(50) is None
    assert procs.tab_processes(50) == []


def test_claude_found_among_the_parents(
    monkeypatch: pytest.MonkeyPatch, ps: RunPs
) -> None:
    monkeypatch.setattr(procs.os, "getppid", lambda: 300)

    assert procs.find_claude_pid() == 200


def test_the_terminal_device_of_a_process(ps: RunPs) -> None:
    assert procs.tty_of(400) == "/dev/ttys003"
    assert procs.tty_of(100) is None


def test_an_environment_variable_from_ps_e(ps: RunPs) -> None:
    ps.table[200].command = "claude --resume s1 -- 'TERM_PROGRAM=x HOME=/tmp'"
    ps.table[200].environment = "GHOSTTY_SURFACE_ID=0x1a HOME=/Users/user PROMPT=a b"

    assert procs._ps_environ_var(200, "GHOSTTY_SURFACE_ID") == "0x1a"
    assert procs._ps_environ_var(200, "PROMPT") == "a"
    assert procs._ps_environ_var(200, "HOME") == "/Users/user"
    assert procs._ps_environ_var(200, "TERM_PROGRAM") is None
    assert procs._ps_environ_var(999, "HOME") is None
    assert ["ps", "-E", "-ww", "-p", "200", "-o", "command="] in ps.calls


def test_the_boot_time_on_linux_is_the_kernel_s(monkeypatch, tmp_path):
    (tmp_path / "stat").write_text("cpu  1 2 3\nbtime 1796551200\nprocesses 42\n")
    monkeypatch.setattr(procs, "LINUX", True)
    monkeypatch.setattr(procs, "PROC", tmp_path)

    assert boot_time() == 1796551200.0


def test_the_boot_time_off_linux_is_asked_of_sysctl(monkeypatch):
    calls = []

    def sysctl(argv, **kwargs):
        calls.append(argv)
        out = "{ sec = 1796551200, usec = 123456 } Sun Dec  6 09:20:00 2026\n"
        return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")

    monkeypatch.setattr(procs, "LINUX", False)
    monkeypatch.setattr(subprocess, "run", sysctl)

    assert boot_time() == 1796551200.0
    assert calls == [["sysctl", "-n", "kern.boottime"]]


@pytest.mark.parametrize("linux", [True, False])
def test_a_boot_time_that_cannot_be_told_is_none(monkeypatch, tmp_path, linux):
    def no_sysctl(argv, **kwargs):
        raise FileNotFoundError(argv[0])

    monkeypatch.setattr(procs, "LINUX", linux)
    monkeypatch.setattr(procs, "PROC", tmp_path)
    monkeypatch.setattr(subprocess, "run", no_sysctl)

    assert boot_time() is None


@pytest.mark.spawns
def test_the_boot_time_of_this_machine_is_before_this_test_started():
    booted = boot_time()

    assert booted is not None
    assert 0 < booted < time.time()


@pytest.mark.spawns
def test_client_watch_observes_a_real_exit() -> None:
    with subprocess.Popen(
        ["cat"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as child:
        assert child.stdin is not None
        assert child.stdout is not None
        child.stdin.write(b"ready\n")
        child.stdin.flush()
        assert child.stdout.readline() == b"ready\n"
        with procs.watch_process(child.pid) as alive:
            assert alive()
            child.stdin.close()
            child.wait(timeout=5)
            assert not alive()


@pytest.mark.spawns
@pytest.mark.skipif(not procs.LINUX, reason="Linux process images")
@pytest.mark.parametrize("event", ["exit", "exec", "live"])
def test_linux_watch_process_image(event, monkeypatch):
    import os

    # Start as a shell, then keep it, replace it or leave an unreaped zombie.
    with subprocess.Popen(
        [
            "sh",
            "-c",
            'echo ready; read x; case "$x" in exec) exec cat;; live) cat;; esac',
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as child:
        assert child.stdin is not None
        assert child.stdout is not None
        assert child.stdout.readline() == b"ready\n"
        with procs.watch_process(child.pid) as alive:
            child.stdin.write((event + "\n").encode())
            child.stdin.flush()
            if event == "exit":
                os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOWAIT)
            else:
                child.stdin.write(b"ready\n")
                child.stdin.flush()
                assert child.stdout.readline() == b"ready\n"

            # Poll only the armed watch. No fresh process enumeration or argv
            # lookup is safe after the input and binding checks.
            def unexpected(*args):
                pytest.fail("late process lookup")

            monkeypatch.setattr(procs, "info", unexpected)
            monkeypatch.setattr(procs, "_codex_args", unexpected)
            assert alive() == (event == "live")
