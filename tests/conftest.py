from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from cc_tty import accounts, claude, dbus, layout, locks, procs, runs, selfcmd
from cc_tty.commands import open_tab, settle
from cc_tty.terminals.ghostty import a11y, linux
from cc_tty.waiting import files, lock, moves, watcher

# Integration tests drive a real Ghostty: opt in with CC_TTY_INTEGRATION=1.
collect_ignore = [] if os.environ.get("CC_TTY_INTEGRATION") else ["integration"]
INTEGRATION = Path(__file__).parent / "integration"

DESKTOP_PROGRAMS = frozenset({"ghostty", "gdbus", "osascript"})
# `procs` reads processes through `ps` on macOS.
HARMLESS_PROGRAMS = frozenset({"ps"})

# `isolated_home` stubs it: its own test needs the real one.
real_snapshot_soon = layout.snapshot_soon
real_detached = selfcmd.detached


def _program(args: Any, kwargs: dict[str, Any]) -> str:
    if kwargs.get("executable"):
        return Path(os.fsdecode(kwargs["executable"])).name
    if isinstance(args, (str, bytes, os.PathLike)):
        command = os.fsdecode(args)
        words = shlex.split(command) if kwargs.get("shell") else [command]
    else:
        words = [os.fsdecode(arg) for arg in args]
    return Path(words[0]).name if words else ""


STUB = """#!/bin/sh
echo "$(basename "$0") $*" >> "$(dirname "$0")/reached"
echo "a test's process reached the desktop: $(basename "$0") $*" >&2
exit 97
"""


def desktop_stubs(tmp_path: Path) -> Path:
    """A directory of programs named as the desktop's, each noting that it ran."""
    stubs = tmp_path / "desktop-stubs"
    if not stubs.exists():
        stubs.mkdir()
        for program in DESKTOP_PROGRAMS:
            (stubs / program).write_text(STUB)
            (stubs / program).chmod(0o755)
    return stubs


def fail_if_desktop_reached(stubs: Path) -> None:
    reached = stubs / "reached"
    if reached.exists():
        commands = reached.read_text().splitlines()
        reached.unlink()
        pytest.fail(f"a process the test started reached the desktop: {commands}")


@pytest.fixture(autouse=True)
def no_stray_process(request, monkeypatch, tmp_path):
    """Fail a test that reaches the desktop, itself or through a program it starts,
    leaves a process behind, starts a program without `@pytest.mark.spawns` or
    signals a process it did not start."""
    if INTEGRATION in request.node.path.parents:
        yield
        return
    spawns = request.node.get_closest_marker("spawns") is not None
    started: set[int] = set()

    def check(program: str, command: Any) -> None:
        if program in DESKTOP_PROGRAMS:
            pytest.fail(f"a test reached the desktop: {command!r}")
        if not spawns and program not in HARMLESS_PROGRAMS:
            pytest.fail(f"a test started {command!r} without @pytest.mark.spawns")

    class GuardedPopen(subprocess.Popen):
        def __init__(self, args: Any, *rest: Any, **kwargs: Any) -> None:
            if kwargs.get("start_new_session") or (
                kwargs.get("process_group") is not None
            ):
                pytest.fail(f"a test started a detached process: {args!r}")
            check(_program(args, kwargs), args)
            super().__init__(args, *rest, **kwargs)
            started.add(self.pid)

    def guarded_spawn(spawn: Callable[..., int]) -> Callable[..., int]:
        def call(path: Any, argv: Any, *rest: Any, **kwargs: Any) -> int:
            check(Path(os.fsdecode(path)).name, argv)
            pid = spawn(path, argv, *rest, **kwargs)
            started.add(pid)
            return pid

        return call

    real_kill, real_killpg = os.kill, os.killpg

    def kill(pid: int, signum: int) -> None:
        if signum != 0 and pid not in started:
            pytest.fail(f"a test sent signal {signum} to pid {pid}, not its own")
        real_kill(pid, signum)

    def killpg(pgid: int, signum: int) -> None:
        if signum != 0 and pgid not in started:
            pytest.fail(f"a test sent signal {signum} to group {pgid}, not its own")
        real_killpg(pgid, signum)

    def refused(name: str) -> Callable[..., None]:
        def call(*args: Any, **kwargs: Any) -> None:
            pytest.fail(f"a test called os.{name}{args!r}")

        return call

    monkeypatch.setattr(subprocess, "Popen", GuardedPopen)
    monkeypatch.setattr(os, "kill", kill)
    monkeypatch.setattr(os, "killpg", killpg)
    # `subprocess` itself starts some programs through `os.posix_spawn`.
    for name in ("posix_spawn", "posix_spawnp"):
        if hasattr(os, name):
            monkeypatch.setattr(os, name, guarded_spawn(getattr(os, name)))
    for name in ("system", "execv", "execve", "execvp", "execvpe", "fork", "forkpty"):
        monkeypatch.setattr(os, name, refused(name))
    if not spawns:
        yield
        return
    stubs = desktop_stubs(tmp_path)
    monkeypatch.setenv("PATH", f"{stubs}{os.pathsep}{os.environ.get('PATH', '')}")
    yield
    fail_if_desktop_reached(stubs)


def loaded_modules() -> dict[str, ModuleType]:
    return {
        name: module
        for name, module in sys.modules.items()
        if name.split(".")[0] == "cc_tty"
    }


def swapped_modules(before: dict[str, ModuleType]) -> list[str]:
    """The modules of `before` that `sys.modules` no longer holds: the tests that
    imported them would patch objects the code no longer runs."""
    return sorted(
        name for name, module in before.items() if sys.modules.get(name) is not module
    )


_MODULES_BEFORE = pytest.StashKey[dict[str, ModuleType]]()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_setup(item: pytest.Item) -> Iterator[None]:
    item.stash[_MODULES_BEFORE] = loaded_modules()
    return (yield)


# Around the teardown, not in a fixture: `monkeypatch` has put back what it removed.
@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item: pytest.Item) -> Iterator[None]:
    result = yield
    if swapped := swapped_modules(item.stash[_MODULES_BEFORE]):
        pytest.fail(f"a test dropped or replaced loaded modules: {swapped}")
    return result


class FakeClock:
    """`time` for the modules that wait: a sleep moves the clock on at once, so a
    wait for a deadline ends without the test waiting."""

    def __init__(self) -> None:
        self.slept = 0.0

    def sleep(self, seconds: float) -> None:
        self.slept += seconds

    def monotonic(self) -> float:
        return time.monotonic() + self.slept

    def time(self) -> float:
        return time.time() + self.slept

    def time_ns(self) -> int:
        return time.time_ns() + int(self.slept * 1e9)


WAITING_MODULES = (files, lock, moves, watcher, open_tab, settle, linux, locks)


@pytest.fixture(autouse=True)
def fake_clock(monkeypatch):
    clock = FakeClock()
    for module in WAITING_MODULES:
        monkeypatch.setattr(module, "time", clock)
    return clock


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    # Where GLib's tools look for the session bus once its address is gone.
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "runtime"))
    for var in (
        "CLAUDE_CONFIG_DIR",
        "CLAUDE_PID",
        "CODEX_THREAD_ID",
        "CLAUDE_CODE_ENTRYPOINT",
        "CLAUDECODE",
        "GHOSTTY_SURFACE_ID",
        "TERM_PROGRAM",
        "DBUS_SESSION_BUS_ADDRESS",
    ):
        monkeypatch.delenv(var, raising=False)
    for var in list(os.environ):
        if var.startswith(("CC_TTY_", "CLAUDE_PLUGIN_OPTION_")):
            monkeypatch.delenv(var)
    # The test process runs in a real terminal: never read its tab from /proc, and
    # never depend on which `claude` is installed.
    monkeypatch.setattr(procs, "environ_var", lambda pid, name: None)
    # Nor list the Codex tabs open on it.
    monkeypatch.setattr(procs, "_own_pids", lambda comm: [])
    # Nor date anything by when the machine running the tests booted.
    monkeypatch.setattr(procs, "boot_time", lambda: None)
    monkeypatch.setattr(claude, "executable", lambda: "claude")
    # Asking the user's shell which account a new terminal picks runs their startup
    # files.
    monkeypatch.setattr(accounts, "new_terminal_config_dir", lambda directory: None)
    # A detached process outliving the test, in a home that goes with it.
    monkeypatch.setattr(runs, "settle_later", lambda: None)
    monkeypatch.setattr(selfcmd, "detached", lambda *args: None)
    monkeypatch.setattr("cc_tty.waiting.watcher.ensure_watching", lambda: None)
    monkeypatch.setattr(layout, "snapshot_soon", lambda *args, **kwargs: False)
    monkeypatch.setattr(dbus, "_connections", {})
    monkeypatch.setattr(linux, "_ghostty", None)
    monkeypatch.setattr(a11y, "_address", None)
    monkeypatch.setattr(a11y, "_app", None)
    monkeypatch.setattr(a11y, "_seen", {})
    claude.account_email.cache_clear()
    yield home
    claude.account_email.cache_clear()


def write_transcript(
    config_dir: Path,
    session_id: str,
    cwd: str,
    *,
    title: str | None = None,
    entrypoint: str = "cli",
    mtime: float | None = None,
) -> Path:
    project = config_dir / "projects" / cwd.replace("/", "-")
    project.mkdir(parents=True, exist_ok=True)
    path = project / f"{session_id}.jsonl"
    entries = [
        {"type": "user", "cwd": cwd, "entrypoint": entrypoint, "sessionId": session_id}
    ]
    if title:
        entries.append(
            {"type": "custom-title", "customTitle": title, "sessionId": session_id}
        )
    path.write_text("\n".join(json.dumps(e) for e in entries) + "\n")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def write_account(state_file: Path, email: str) -> None:
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({"oauthAccount": {"emailAddress": email}}))


class FakePs:
    """macOS `ps` as `procs` runs it, for a process table the test fills: pid to
    parent, `etime` and executable path."""

    LSTART = "Wed Dec  2 11:26:49 2026"
    INFO = "ppid=,etime=,lstart=,comm="

    def __init__(self) -> None:
        self.processes: dict[int, tuple[int, str, str]] = {}
        self.table_fails = False
        self.calls: list[tuple[str, ...]] = []

    def _fields(self, pid: int) -> str:
        parent, etime, path = self.processes[pid]
        return f"{parent:>5} {etime:>11} {self.LSTART}     {path}"

    def __call__(self, *args: str) -> str | None:
        self.calls.append(args)
        if args == ("-axww", "-o", f"pid=,{self.INFO}"):
            if self.table_fails:
                return None
            lines = [f"{pid:>5} {self._fields(pid)}" for pid in self.processes]
            return "\n".join(lines).strip() or None
        flags, pid_arg, columns = args[:2], args[2], args[3:]
        assert flags == ("-ww", "-p"), args
        assert columns == ("-o", self.INFO), args
        pid = int(pid_arg)
        return self._fields(pid).strip() if pid in self.processes else None


@pytest.fixture
def fake_ps(monkeypatch) -> FakePs:
    """Off Linux, with `ps` answering from a `FakePs`."""
    fake = FakePs()
    monkeypatch.setattr(procs, "LINUX", False)
    monkeypatch.setattr(procs, "_run_ps", fake)
    return fake
