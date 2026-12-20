from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from cc_tty import state
from cc_tty.cli import main
from cc_tty.sessions import Session
from cc_tty.terminals import Error, Unresponsive, Unsupported
from cc_tty.terminals.ghostty import a11y, linux
from tests.modes import mode, open_to_others, umask


@pytest.mark.skipif(sys.platform == "darwin", reason="setup is a no-op on macOS")
def test_setup_includes_the_pane_config_once(
    capsys: pytest.CaptureFixture[str], isolated_home: Path
) -> None:
    config = isolated_home / ".config" / "ghostty" / "config"
    config.parent.mkdir(parents=True)
    config.write_text("theme = dark")

    assert main(["setup"]) == 0
    assert main(["setup"]) == 0

    lines = config.read_text().splitlines()
    assert lines[0] == "theme = dark"
    assert lines.count(linux.include_line()) == 1
    assert linux.pane_config_included()
    assert linux.pane_config().exists()
    assert "Nothing to set up" in capsys.readouterr().out


def test_setup_prefers_config_ghostty(isolated_home: Path) -> None:
    new_style = isolated_home / ".config" / "ghostty" / "config.ghostty"
    new_style.parent.mkdir(parents=True)
    new_style.touch()

    linux.include_pane_config()

    assert linux.include_line() in new_style.read_text()
    assert not (new_style.parent / "config").exists()


def test_split_needs_the_setup(isolated_home: Path) -> None:
    with pytest.raises(Unsupported, match="cc-tty setup"):
        linux.LinuxBackend().split("claude", "right")


def test_split_sets_the_command_for_the_split_only(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> None:
    linux.include_pane_config()
    monkeypatch.setenv("GHOSTTY_SURFACE_ID", "0x10")
    monkeypatch.setattr(linux, "active_window_path", lambda: "/w/2")
    monkeypatch.setattr(linux, "_focused_known_surface", lambda: None)
    calls: list[tuple[str, str]] = []
    seen_config: list[str] = []

    def activate(path: str, action: str, parameter: str = "[]") -> None:
        calls.append((path, action))
        if action.startswith("split-"):
            seen_config.append(linux.pane_config().read_text())
            assert linux.pending_pane().read_text().endswith("claude --name api\n")
            linux.pending_pane().unlink()

    monkeypatch.setattr(linux, "_gdbus_activate", activate)

    linux.LinuxBackend().split("claude --name api", "down")

    assert calls == [
        (linux.DBUS_PATH, "present-surface"),
        (linux.DBUS_PATH, "reload-config"),
        (linux.DBUS_PATH, "present-surface"),
        ("/w/2", "split-down"),
        (linux.DBUS_PATH, "reload-config"),
    ]
    assert seen_config[0].endswith(f"\ncommand = /bin/sh {linux.pane_dispatcher()}\n")
    assert linux.pane_config().read_text() == linux.PANE_CONFIG_IDLE


def test_what_a_split_writes_is_for_its_owner_only_whatever_the_umask(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> None:
    monkeypatch.setenv("GHOSTTY_SURFACE_ID", "0x10")
    monkeypatch.setattr(linux, "active_window_path", lambda: "/w/2")
    monkeypatch.setattr(linux, "_focused_known_surface", lambda: None)
    during: list[dict[str, str]] = []
    included: list[str] = []

    def activate(path: str, action: str, parameter: str = "[]") -> None:
        if action.startswith("split-"):
            during.append(open_to_others(state.state_dir()))
            assert mode(linux.pane_dispatcher()) == 0o700
            assert mode(linux.pending_pane()) == 0o600
            # Ghostty, run by the same user, includes the config as the split opens.
            included.append(linux.pane_config().read_text())
            linux.pending_pane().unlink()

    monkeypatch.setattr(linux, "_gdbus_activate", activate)

    with umask(0o002):
        linux.include_pane_config()
        linux.LinuxBackend().split("claude --name api", "down")

    assert during == [{}]
    assert included[0].endswith(f"\ncommand = /bin/sh {linux.pane_dispatcher()}\n")
    assert open_to_others(state.state_dir()) == {}
    assert mode(linux.pane_config()) == 0o600
    assert linux.pane_config().read_text() == linux.PANE_CONFIG_IDLE


def test_a_pane_config_left_set_is_put_back_for_its_owner_only(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> None:
    monkeypatch.setattr(linux, "terminal_pid", lambda: None)
    with umask(0o002):
        linux.pane_config().parent.mkdir(parents=True)
        linux.pane_config().write_text("command = /bin/sh /tmp/pane\n")

        assert linux.repair_pane_config()

    assert linux.pane_config().read_text() == linux.PANE_CONFIG_IDLE
    assert open_to_others(state.state_dir()) == {}


def test_active_window_is_found_through_accessibility(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(linux, "window_paths", lambda: ["/w/1", "/w/4"])
    monkeypatch.setattr(
        linux,
        "accessible_windows",
        lambda with_tabs: [{"active": False}, {"active": True}],
    )

    assert linux.active_window_path() == "/w/4"


def test_active_window_needs_accessibility_with_several_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(linux, "window_paths", lambda: ["/w/1", "/w/4"])
    monkeypatch.setattr(linux, "accessible_windows", lambda with_tabs: None)
    monkeypatch.setattr(a11y, "unreachable", lambda: None)

    with pytest.raises(Unsupported, match="accessibility bus does not answer"):
        linux.active_window_path()


def test_active_window_tells_the_accessibility_socket_gone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(linux, "window_paths", lambda: ["/w/1", "/w/4"])
    monkeypatch.setattr(linux, "accessible_windows", lambda with_tabs: None)
    monkeypatch.setattr(a11y, "unreachable", lambda: "its socket is gone")

    with pytest.raises(Unsupported, match="its socket is gone"):
        linux.active_window_path()


def test_split_gives_the_focus_back_to_the_tab_that_had_it(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> None:
    linux.include_pane_config()
    monkeypatch.setenv("GHOSTTY_SURFACE_ID", "0x10")
    monkeypatch.setattr(linux, "active_window_path", lambda: "/w/2")
    monkeypatch.setattr(
        linux,
        "accessible_windows",
        lambda with_tabs: [{"title": "✳ web", "active": True}],
    )
    monkeypatch.setattr(
        linux.sessions,
        "live",
        lambda: [
            Session("a", 1, "/src/api", "api", None, None, None, "0x10"),
            Session("w", 2, "/src/web", "web", None, None, None, "0x20"),
        ],
    )
    presented: list[str] = []

    def activate(path: str, action: str, parameter: str = "[]") -> None:
        if action == "present-surface":
            presented.append(parameter)
        if action.startswith("split-"):
            linux.pending_pane().unlink()

    monkeypatch.setattr(linux, "_gdbus_activate", activate)

    linux.LinuxBackend().split("claude", "right")

    assert presented == ["[<uint64 16>]", "[<uint64 16>]", "[<uint64 32>]"]


def test_known_tab_surface_needs_a_single_match(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        linux.sessions,
        "live",
        lambda: [
            Session("a", 1, "/a", "web", None, None, None, "0x1"),
            Session("b", 2, "/b", "web", None, None, None, "0x2"),
        ],
    )
    monkeypatch.setattr(linux.runs, "live", lambda kind=None: [])

    assert linux._known_tab_surface("✳ web") is None
    assert linux._known_tab_surface("▶ web") is None
    assert linux._known_tab_surface("bash") is None


def _split_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    linux.include_pane_config()
    monkeypatch.setattr(linux, "active_window_path", lambda: "/w/2")
    monkeypatch.setattr(linux, "_focused_known_surface", lambda: None)


def test_a_failed_split_leaves_no_pending_pane_and_the_config_idle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _split_ready(monkeypatch)

    def activate(path: str, action: str, parameter: str = "[]") -> None:
        if action.startswith("split-"):
            raise Error("Ghostty's split-down failed: no window")
        if action == "reload-config" and not linux.pane_config_left_set():
            raise Unresponsive("Ghostty did not answer Ghostty's reload-config")

    monkeypatch.setattr(linux, "_gdbus_activate", activate)

    with pytest.raises(Error, match="split-down failed"):
        linux.LinuxBackend().split("claude", "down")

    assert not linux.pending_pane().exists()
    assert linux.pane_config().read_text() == linux.PANE_CONFIG_IDLE
    assert not list(linux.registry.state_dir().glob("pane-*"))


def _no_pane(path: str, action: str, parameter: str = "[]") -> None:
    """Ghostty taking every call, and no terminal ever running the dispatcher."""


def test_a_split_whose_pane_never_takes_its_script_fails_after_the_wait(
    monkeypatch: pytest.MonkeyPatch, fake_clock: Any
) -> None:
    _split_ready(monkeypatch)
    monkeypatch.setattr(linux, "_gdbus_activate", _no_pane)

    with pytest.raises(Error, match="no pane ran the command within 10 s"):
        linux.LinuxBackend().split("npm run dev", "down")

    assert fake_clock.slept == pytest.approx(linux.PANE_START_TIMEOUT, abs=0.2)
    assert not list(linux.registry.state_dir().glob("pane-pending*"))
    assert linux.pane_config().read_text() == linux.PANE_CONFIG_IDLE


class _TakenAsTheWaitEnds:
    """A clock of its own, a terminal taking the pending pane once it was last seen
    still there."""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        if self.now >= linux.PANE_START_TIMEOUT:
            linux.pending_pane().unlink(missing_ok=True)
        return self.now

    def time(self) -> float:
        return 1_000_000.0 + self.now

    def sleep(self, seconds: float) -> None:
        self.now = round(self.now + seconds, 3)


def test_a_pane_taking_its_script_as_the_wait_ends_has_started(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _split_ready(monkeypatch)
    monkeypatch.setattr(linux, "_gdbus_activate", _no_pane)
    clock = _TakenAsTheWaitEnds()
    monkeypatch.setattr(linux, "time", clock)

    linux.LinuxBackend().split("npm run dev", "down")

    assert clock.now == linux.PANE_START_TIMEOUT


def test_the_pending_pane_outlives_the_wait_for_it(
    monkeypatch: pytest.MonkeyPatch, fake_clock: Any
) -> None:
    _split_ready(monkeypatch)
    deadlines: list[int] = []

    def activate(path: str, action: str, parameter: str = "[]") -> None:
        if action.startswith("split-"):
            first_line = linux.pending_pane().read_text().splitlines()[0]
            deadlines.append(int(first_line.split()[-1]))
            linux.pending_pane().unlink()

    monkeypatch.setattr(linux, "_gdbus_activate", activate)
    before = fake_clock.time()

    linux.LinuxBackend().split("npm run dev", "down")

    assert deadlines[0] >= before + linux.PANE_START_TIMEOUT


def test_split_exits_1_and_closes_its_record_when_the_pane_never_runs_its_command(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    isolated_home: Path,
) -> None:
    _split_ready(monkeypatch)
    monkeypatch.setattr(linux, "_gdbus_activate", _no_pane)
    monkeypatch.setattr(linux.LinuxBackend, "missing", lambda self: None)
    monkeypatch.setattr("cc_tty.terminals.backend", linux.LinuxBackend)

    assert main(["split", "down", str(isolated_home), "--run", "npm run dev"]) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "cc-tty: no pane ran the command within 10 s of the split: a pane "
        "Ghostty opened anyway does not run it.\n"
    )
    (record,) = linux.runs.all_records()
    assert record.end_reason == linux.registry.CLOSED


def test_a_split_gives_up_on_a_lock_held_too_long(
    monkeypatch: pytest.MonkeyPatch, fake_clock: Any
) -> None:
    _split_ready(monkeypatch)
    monkeypatch.setattr(
        linux, "_gdbus_activate", lambda *a: pytest.fail("no call under a held lock")
    )

    held = linux.locks.exclusive(linux.registry.state_dir() / "ghostty-pane.lock", 0)
    refused = pytest.raises(Error, match="another split is still under way")
    with held, refused:
        linux.LinuxBackend().split("claude", "down")

    assert fake_clock.slept == pytest.approx(linux.PANE_LOCK_TIMEOUT, abs=0.2)


@pytest.mark.parametrize(
    ("raised", "expected", "message"),
    [
        (
            subprocess.TimeoutExpired(["gdbus"], 5),
            Unresponsive,
            "Ghostty did not answer Ghostty's split-down within 5 s",
        ),
        (
            subprocess.CalledProcessError(
                1, ["gdbus"], stderr="Error: GDBus.Error\nNo such object\n"
            ),
            Error,
            "Ghostty's split-down failed: No such object",
        ),
        (
            FileNotFoundError(2, "No such file or directory"),
            Error,
            "Ghostty's split-down: cannot run gdbus: No such file or directory",
        ),
    ],
)
def test_a_failing_call_is_one_line(
    monkeypatch: pytest.MonkeyPatch,
    raised: Exception,
    expected: type[Error],
    message: str,
) -> None:
    def run(argv: list[str], **kwargs: Any) -> None:
        raise raised

    monkeypatch.setattr(linux.subprocess, "run", run)

    with pytest.raises(expected) as caught:
        linux._gdbus_activate("/w/1", "split-down")

    assert str(caught.value) == message


def test_every_call_has_a_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    def run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append({"argv": argv, **kwargs})
        return subprocess.CompletedProcess(argv, 0, "", "")

    def no_bus(*args: object) -> int:
        raise linux.dbus.Error("no bus address")

    monkeypatch.setattr(linux.subprocess, "run", run)
    monkeypatch.setattr(linux.dbus, "call_uint", no_bus)
    monkeypatch.setattr(linux, "_caller_surface", lambda: None)
    backend = linux.LinuxBackend()

    linux._gdbus_activate("/w/1", "split-down")
    linux._owner_pid()
    linux.window_paths()
    backend.open_tabs(["claude"], "current-window")
    backend.open_tabs(["claude"], "new-window")

    assert [c["argv"][:2] for c in calls] == [
        ["gdbus", "call"],
        ["gdbus", "call"],
        ["gdbus", "introspect"],
        ["ghostty", "+new-tab"],
        ["ghostty", "+new-window"],
    ]
    assert all(c["timeout"] for c in calls)


def _stuck() -> None:
    linux.include_pane_config()
    linux.pane_config().write_text(
        f"{linux.PANE_CONFIG_IDLE}command = /bin/sh /gone/pane.sh\n"
    )
    linux.pending_pane().write_text('# until 0\nrm -f -- "$0"\nclaude\n')


def test_repair_puts_back_the_idle_config_and_reloads_ghostty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stuck()
    monkeypatch.setattr(linux, "terminal_pid", lambda: 1234)
    calls: list[str] = []
    monkeypatch.setattr(
        linux, "_gdbus_activate", lambda path, action: calls.append(action)
    )

    assert linux.repair_pane_config()

    assert linux.pane_config().read_text() == linux.PANE_CONFIG_IDLE
    assert not linux.pending_pane().exists()
    assert calls == ["reload-config"]
    assert not linux.repair_pane_config()


def test_repair_leaves_a_running_split_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    _stuck()
    monkeypatch.setattr(linux, "terminal_pid", lambda: pytest.fail("not asked"))

    with linux.locks.exclusive(linux.registry.state_dir() / "ghostty-pane.lock", 0):
        assert not linux.repair_pane_config()

    assert linux.pane_config_left_set()
    assert linux.pending_pane().exists()


def test_repair_runs_no_gdbus_when_ghostty_is_off_the_bus(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stuck()

    def refused(*args: object) -> int:
        raise linux.dbus.Refused("NameHasNoOwner")

    monkeypatch.setattr(linux.dbus, "call_uint", refused)
    monkeypatch.setattr(
        linux.subprocess, "run", lambda *a, **kw: pytest.fail("no gdbus expected")
    )

    assert linux.repair_pane_config()
    assert linux.pane_config().read_text() == linux.PANE_CONFIG_IDLE


@pytest.mark.skipif(sys.platform == "darwin", reason="setup is a no-op on macOS")
def test_setup_repairs_a_stuck_config(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stuck()
    monkeypatch.setattr(linux, "terminal_pid", lambda: None)

    assert main(["setup"]) == 0

    assert linux.pane_config().read_text() == linux.PANE_CONFIG_IDLE
    assert "interrupted split" in capsys.readouterr().out


@pytest.mark.skipif(sys.platform == "darwin", reason="Linux checks")
def test_doctor_warns_about_a_stuck_config(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stuck()
    # By name: another test may have imported the module again.
    monkeypatch.setattr("cc_tty.commands.doctor._run", lambda argv: None)
    monkeypatch.setattr("cc_tty.idle.seconds", lambda: None)
    monkeypatch.setattr(
        "cc_tty.terminals.ghostty.linux.accessible_windows", lambda with_tabs: None
    )

    main(["doctor"])

    assert any(
        line.startswith("[warn] pane config") and "cc-tty setup" in line
        for line in capsys.readouterr().out.splitlines()
    )


@pytest.fixture
def pane_shell(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A stand-in for the user's shell: `-l` alone records a login shell, `-l FILE`
    runs FILE."""
    out = tmp_path / "out"
    shell = tmp_path / "shell"
    shell.write_text(
        '#!/bin/sh\n[ "$1" = "-l" ] && shift\n'
        'if [ $# -eq 0 ]; then echo login >> "$OUT"; exit 0; fi\n'
        'exec /bin/sh "$@"\n'
    )
    shell.chmod(0o700)
    monkeypatch.setenv("OUT", str(out))
    monkeypatch.setenv("SHELL", str(shell))
    linux.include_pane_config()
    return out


def _new_terminal() -> None:
    subprocess.run(
        ["/bin/sh", str(linux.pane_dispatcher())],
        stdin=subprocess.DEVNULL,
        check=True,
        timeout=10,
    )


def _pending(until: float) -> None:
    linux.pending_pane().write_text(
        f'# until {int(until)}\nrm -f -- "$0"\necho pane >> "$OUT"\n'
    )


@pytest.mark.spawns
def test_the_dispatcher_runs_a_fresh_pane_once(pane_shell: Path) -> None:
    _pending(time.time() + 60)

    _new_terminal()
    _new_terminal()

    assert pane_shell.read_text().splitlines() == ["pane", "login"]
    assert not list(linux.registry.state_dir().glob("pane-pending*"))


def _login_shell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, body: str
) -> None:
    shell = tmp_path / "bin" / name
    shell.parent.mkdir(exist_ok=True)
    shell.write_text(f'#!/bin/sh\n[ "$1" = "-l" ] && shift\n{body}')
    shell.chmod(0o700)
    monkeypatch.setenv("SHELL", str(shell))


@pytest.mark.spawns
def test_an_sh_like_login_shell_runs_the_pane_itself(
    pane_shell: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _login_shell(
        tmp_path, monkeypatch, "bash", 'echo "bash $1" >> "$OUT"\nexec /bin/sh "$@"\n'
    )
    _pending(time.time() + 60)

    _new_terminal()

    lines = pane_shell.read_text().splitlines()
    assert lines[0].startswith(f"bash {linux.pending_pane()}.")
    assert lines[1:] == ["pane"]


@pytest.mark.spawns
def test_a_login_shell_of_another_kind_hands_the_pane_to_sh(
    pane_shell: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Like fish: it reads no sh file, and runs a command line it is given.
    _login_shell(
        tmp_path,
        monkeypatch,
        "fish",
        '[ "$1" = "-c" ] || { echo refused >> "$OUT"; exit 1; }\nexec /bin/sh "$@"\n',
    )
    _pending(time.time() + 60)

    _new_terminal()

    assert pane_shell.read_text().splitlines() == ["pane"]
    assert not list(linux.registry.state_dir().glob("pane-pending*"))


@pytest.mark.spawns
def test_the_dispatcher_gives_a_login_shell_past_the_deadline(
    pane_shell: Path,
) -> None:
    _pending(time.time() - 1)

    _new_terminal()

    assert pane_shell.read_text().splitlines() == ["login"]
    assert not list(linux.registry.state_dir().glob("pane-pending*"))


@pytest.mark.spawns
def test_the_dispatcher_gives_a_login_shell_with_nothing_pending(
    pane_shell: Path,
) -> None:
    _new_terminal()

    assert pane_shell.read_text().splitlines() == ["login"]
