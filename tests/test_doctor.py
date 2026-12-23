from __future__ import annotations

import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from cc_tty import (
    __version__,
    attention,
    idle,
    procs,
    registry,
    runs,
    sessions,
    terminals,
)
from cc_tty.cli import main
from cc_tty.commands import doctor
from cc_tty.terminals.ghostty import a11y, linux, macos
from cc_tty.waiting import files
from tests.conftest import write_account

EMAIL = "jane.doe@example.com"
README = Path(__file__).parent.parent / "README.md"


class Machine:
    """What doctor would find on a machine, all of it stubbed."""

    def __init__(self) -> None:
        self.replies: dict[str, str | None] = {
            "gdbus call": "(true,)",
            "ghostty +version": "Ghostty 1.4.0\n\nVersion\n  - version: 1.4.0",
            "claude --version": "2.1.337 (Claude Code)",
            "/usr/bin/cc-tty --version": __version__,
        }
        self.missing: set[str] = set()
        self.windows: list[dict[str, object]] | None = [{"active": True}]
        self.a11y_unreachable: str | None = None
        self.idle: float | None = 12.0
        self.watching = True
        self.live: list[sessions.Session] = []


@pytest.fixture
def machine(monkeypatch: pytest.MonkeyPatch) -> Machine:
    found = Machine()

    def run(argv: list[str]) -> str | None:
        return found.replies.get(" ".join(argv[:2]))

    def which(tool: str) -> str | None:
        return None if tool in found.missing else f"/usr/bin/{tool}"

    monkeypatch.setattr(doctor, "_run", run)
    monkeypatch.setattr(doctor, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(shutil, "which", which)
    monkeypatch.setattr(linux, "pane_config_included", lambda: True)
    monkeypatch.setattr(
        linux, "accessible_windows", lambda with_tabs=True: found.windows
    )
    monkeypatch.setattr(a11y, "unreachable", lambda: found.a11y_unreachable)
    monkeypatch.setattr(terminals, "backend", linux.LinuxBackend)
    monkeypatch.setattr(idle, "seconds", lambda: found.idle)
    monkeypatch.setattr("cc_tty.waiting.lock.is_watching", lambda: found.watching)
    monkeypatch.setattr(sessions, "live", lambda: found.live)
    monkeypatch.setattr(procs, "is_alive", lambda pid, start=None: True)
    return found


def _check(label: str) -> doctor.Check:
    found = [c for c in doctor.checks() if c.label == label]
    assert len(found) == 1, f"{label}: {found}"
    return found[0]


def _session(
    session_id: str, in_supported_terminal: bool = True, name: str | None = "api"
) -> sessions.Session:
    return sessions.Session(
        session_id=session_id,
        pid=100,
        cwd="/work/api",
        name=name,
        account=None,
        config_dir=None,
        repo="/work/api",
        terminal_id="0x1" if in_supported_terminal else None,
        in_supported_terminal=in_supported_terminal,
    )


def _record(session_id: str, **fields: object) -> None:
    registry.SessionRecord(  # type: ignore[arg-type]
        session_id=session_id, cwd="/work/api", claude_pid=100, **fields
    ).save()


def _doctor(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str]:
    code = main(["doctor", *args])
    return code, capsys.readouterr().out


def test_doctor_masks_home_paths_and_emails_unless_full(
    machine: Machine, capsys: pytest.CaptureFixture[str], isolated_home: Path
) -> None:
    (isolated_home / ".claude").mkdir()
    write_account(isolated_home / ".claude.json", EMAIL)

    _, masked = _doctor(capsys)
    _, full = _doctor(capsys, "--full")

    assert str(isolated_home) not in masked
    assert EMAIL not in masked
    assert "config ~/.claude" in masked
    assert "j…@e….com" in masked
    assert f"config {isolated_home}/.claude" in full
    assert EMAIL in full


def test_a_config_dir_outside_the_home_is_printed_as_is(
    machine: Machine,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    elsewhere = tmp_path / "accounts" / "work"
    elsewhere.mkdir(parents=True)
    monkeypatch.setenv("CC_TTY_CONFIG_DIRS", str(elsewhere))

    _, out = _doctor(capsys)

    assert f"config {elsewhere}" in out


@pytest.mark.parametrize(
    ("output", "version"),
    [
        ("2.1.337 (Claude Code)", (2, 1, 337)),
        ("Ghostty 1.4.0\n\nVersion\n  - version: 1.4.0", (1, 4, 0)),
        ("claude, version unknown", ()),
        (None, ()),
    ],
)
def test_versions_are_read_from_the_first_dotted_number(output, version):
    assert doctor._version(output, 3) == version


def test_claude_code_too_old_for_the_mod_fails(
    machine: Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    machine.replies["claude --version"] = "2.1.300 (Claude Code)"

    check = _check("Claude Code")
    code, _ = _doctor(capsys)

    assert check.status == doctor.FAIL
    assert "the mod needs 2.1.332+: no band, no naming, no hand-over" in check.detail
    assert code == 1


def test_claude_code_recent_enough_or_unreadable(machine: Machine) -> None:
    assert _check("Claude Code").status == doctor.OK
    machine.replies["claude --version"] = None
    assert _check("Claude Code").status == doctor.WARN


def test_the_minimum_claude_code_is_the_readme_one() -> None:
    required = re.search(r"Claude Code \((\d+\.\d+\.\d+)\+", README.read_text())

    assert required is not None
    assert required.group(1) == doctor._dotted(doctor.MIN_CLAUDE_CODE)


@pytest.mark.parametrize(
    ("output", "status"),
    [
        ("Ghostty 1.4.0", doctor.OK),
        ("Ghostty 1.3.1", doctor.FAIL),
        (None, doctor.WARN),
    ],
)
def test_the_ghostty_version_on_linux(
    machine: Machine, output: str | None, status: str
) -> None:
    machine.replies["ghostty +version"] = output

    assert _check("ghostty").status == status


def test_a_missing_ghostty_or_claude_gives_one_line_each(
    machine: Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    machine.missing = {"ghostty", "claude"}

    code, out = _doctor(capsys)

    assert code == 1
    assert re.search(r"^\[FAIL\] ghostty +not found$", out, re.MULTILINE)
    assert re.search(r"^\[FAIL\] claude +not found$", out, re.MULTILINE)
    assert "Claude Code" not in out
    assert "Traceback" not in out


@pytest.mark.parametrize(
    ("windows", "status", "detail"),
    [
        ([{"active": True}, {}], doctor.OK, "2 Ghostty window(s)"),
        (None, doctor.WARN, "no tab order, no automatic switch"),
        ([], doctor.WARN, "no tab order, no automatic switch"),
    ],
)
def test_the_accessibility_bus(
    machine: Machine,
    windows: list[dict[str, object]] | None,
    status: str,
    detail: str,
) -> None:
    machine.windows = windows

    check = _check("accessibility bus")

    assert check.status == status
    assert detail in check.detail


def test_the_accessibility_bus_socket_gone_is_told(machine: Machine) -> None:
    machine.windows = None
    machine.a11y_unreachable = "the accessibility bus's socket is gone: log out"

    check = _check("accessibility bus")

    assert check.status == doctor.WARN
    assert check.detail.endswith(
        "no automatic switch; the accessibility bus's socket is gone: log out"
    )


def test_the_accessibility_bus_is_not_checked_without_ghostty_on_dbus(
    machine: Machine,
) -> None:
    machine.replies["gdbus call"] = "(false,)"

    assert "not checked" in _check("accessibility bus").detail


def test_no_idle_time_warns_only_with_auto_switch_on(machine: Machine) -> None:
    assert _check("idle time").status == doctor.OK
    machine.idle = None
    check = _check("idle time")
    assert check.status == doctor.OK
    assert "only `auto_switch` needs it" in check.detail

    _record("s1", plugin_options={"auto_switch": "questions"})
    check = _check("idle time")

    assert check.status == doctor.WARN
    assert "`auto_switch` never fires on this desktop" in check.detail


def test_the_watcher(machine: Machine) -> None:
    files.write_running(files.Running(__version__, "/opt/cc_tty", 1, None))
    assert _check("watcher").status == doctor.OK
    machine.watching = False
    assert _check("watcher").status == doctor.OK
    machine.live = [
        _session("s1"),
        _session("s2"),
        _session("s3", in_supported_terminal=False),
    ]

    check = _check("watcher")

    assert check.status == doctor.WARN
    assert "not running though 2 session(s) run in the terminal" in check.detail
    assert "`cc-tty waiting log`" in check.detail


def test_the_watcher_s_version_shows(machine: Machine) -> None:
    files.write_running(files.Running(__version__, "/opt/cc_tty", 1, None))

    check = _check("watcher")

    assert (check.status, check.detail) == (
        doctor.OK,
        f"running, version {__version__}",
    )


@pytest.mark.parametrize(
    ("version", "told"),
    [
        ("0.0.1", "running, version 0.0.1; this cc-tty is {}: replaced once"),
        ("999.0.0", "running, version 999.0.0; this cc-tty is {}: the later one"),
        (None, "does not tell its own (0.8.0 or before); this cc-tty is {}: repl"),
    ],
)
def test_a_watcher_of_another_version_warns(
    machine: Machine, version: str | None, told: str
) -> None:
    if version is not None:
        files.write_running(files.Running(version, "/opt/cc_tty", 1, None))

    check = _check("watcher")

    assert check.status == doctor.WARN
    assert told.format(__version__) in check.detail


def test_a_watcher_not_running_warns_even_without_the_band_nor_switches(
    machine: Machine,
) -> None:
    machine.watching = False
    machine.live = [_session("s1")]
    _record("s1", plugin_options={"band": "switches", "auto_switch": "off"})

    assert _check("watcher").status == doctor.WARN


def test_the_mod_reports_the_sessions_states(machine: Machine) -> None:
    machine.live = [_session("s1"), _session("s2"), _session("s3")]
    _record("s1")
    _record("s2")
    attention.record("s1", attention.WORKING)

    check = _check("mod")

    assert check.status == doctor.OK
    assert check.detail == "1 of 2 report their state"


def test_the_mod_not_loaded(machine: Machine) -> None:
    machine.watching = False
    machine.live = [_session("s1")]
    _record("s1")

    check = _check("mod")

    assert check.status == doctor.WARN
    assert "Claude Code 2.1.332+, then `/reload-plugins`" in check.detail


def _tabs_shown(machine: Machine, *titles: str) -> None:
    machine.windows = [{"title": titles[0], "active": True, "tabs": list(titles)}]


def test_sessions_matched_to_their_tabs_are_counted(machine: Machine) -> None:
    machine.live = [
        _session("s1", name="api"),
        _session("s2", name="web"),
        _session("s3", in_supported_terminal=False, name="docs"),
    ]
    _tabs_shown(machine, "✳ api", "◐ web", "vim")

    check = _check("tabs")

    assert check.status == doctor.OK
    assert check.detail == "2 of 2 sessions matched a tab"


def test_a_session_no_tab_is_titled_after_is_named(machine: Machine) -> None:
    machine.live = [
        _session("s1", name="api"),
        _session("s2", name="web"),
        _session("0123456789", name=None),
    ]
    _tabs_shown(machine, "✳ api", "vim")

    check = _check("tabs")

    assert check.status == doctor.OK
    assert check.detail == (
        "1 of 3 sessions matched a tab; unmatched: 'web', an unnamed session (01234567)"
    )


def test_two_sessions_sharing_a_name_are_told_as_the_reason(machine: Machine) -> None:
    machine.live = [
        _session("s1", name="api"),
        _session("s2", name="api"),
        _session("s3", name="web"),
    ]
    _tabs_shown(machine, "✳ api", "✳ api", "◐ web")

    check = _check("tabs")

    assert check.status == doctor.WARN
    assert check.detail == (
        "1 of 3 sessions matched a tab; unmatched: 'api' (2 sessions share this name)"
    )


def test_a_command_tab_named_as_a_session_is_told_as_the_reason(
    machine: Machine,
) -> None:
    machine.live = [_session("s1", name="dev"), _session("s2", name="web")]
    tab = runs.create("command", "/work/api", "npm run dev", "dev")
    tab.pid = 100
    tab.save()
    _tabs_shown(machine, "✳ dev", "▶ dev", "◐ web")

    check = _check("tabs")

    assert check.status == doctor.WARN
    assert "unmatched: 'dev' (a command tab has this name too)" in check.detail


def test_no_session_matching_a_tab_is_a_problem(
    machine: Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    machine.live = [_session("s1", name="api"), _session("s2", name="web")]
    _tabs_shown(machine, "Claude Code", "Claude Code")

    check = _check("tabs")
    _, out = _doctor(capsys)

    assert check.status == doctor.WARN
    assert check.detail == (
        "0 of 2 sessions matched a tab; unmatched: 'api', 'web': no tab order, no "
        "automatic switch"
    )
    assert re.search(r"^\[warn\] tabs +0 of 2 sessions matched a tab", out, re.M)


def test_tabs_that_cannot_be_read_are_not_matched(machine: Machine) -> None:
    machine.live = [_session("s1")]
    machine.windows = None

    check = _check("tabs")

    assert check.status == doctor.WARN
    assert "not checked" in check.detail


def test_tabs_are_not_read_without_a_session_in_ghostty(
    machine: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    machine.live = [_session("s1", in_supported_terminal=False)]
    monkeypatch.setattr(terminals, "backend", lambda: pytest.fail("Ghostty asked"))

    check = _check("tabs")

    assert check.status == doctor.OK
    assert check.detail == "no session in the terminal to match"


def test_on_macos_the_tabs_are_read_by_the_script_that_leaves_ghostty_closed(
    machine: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    machine.live = [_session("s1", name="api"), _session("s2", name="web")]
    scripts: list[str] = []

    def osascript(script: str, *args: str) -> str:
        scripts.append(script)
        return "1\t✳ api\n1\t◐ web\n2\tvim"

    monkeypatch.setattr(macos, "osascript", osascript)
    monkeypatch.setattr(terminals, "backend", macos.MacOSBackend)

    check = _check("tabs")

    assert check.detail == "2 of 2 sessions matched a tab"
    assert scripts == [macos.LAYOUT]
    assert macos.NOT_RUNNING_GUARD in macos.LAYOUT


def test_sessions_on_another_plugin_version_warn(machine: Machine) -> None:
    _record("s1", plugin_version=__version__)
    assert _check("versions").status == doctor.OK

    _record("s2", plugin_version="0.0.1")
    _record("s3", plugin_version="0.0.1")
    _record("s4")
    check = _check("versions")

    assert check.status == doctor.WARN
    assert check.detail == (
        f"this cc-tty is {__version__}, 2 session(s) run plugin 0.0.1"
    )


def test_the_cli_on_the_path_of_this_version_is_ok(machine: Machine) -> None:
    check = _check("CLI")

    assert check.status == doctor.OK
    assert check.detail == f"/usr/bin/cc-tty, version {__version__}, as this one"


def test_an_older_cli_on_the_path_warns_to_upgrade_it(machine: Machine) -> None:
    machine.replies["/usr/bin/cc-tty --version"] = "0.0.1"

    check = _check("CLI")

    assert check.status == doctor.WARN
    assert check.detail == (
        f"/usr/bin/cc-tty is version 0.0.1, this one {__version__}: "
        "uv tool upgrade cc-tty (or pipx upgrade cc-tty)"
    )


def test_a_newer_cli_on_the_path_warns_to_update_the_plugin(machine: Machine) -> None:
    machine.replies["/usr/bin/cc-tty --version"] = "99.0.0"

    check = _check("CLI")

    assert check.status == doctor.WARN
    assert check.detail.endswith("claude plugin update cc-tty@cc-tty")


def test_no_cli_on_the_path_is_ok(machine: Machine) -> None:
    machine.missing.add("cc-tty")

    check = _check("CLI")

    assert check.status == doctor.OK
    assert check.detail == "not on your PATH: the plugin runs its own"


def test_doctor_exits_0_on_warnings(
    machine: Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    machine.windows = None
    machine.idle = None

    code, out = _doctor(capsys)

    assert "[warn]" in out
    assert "[FAIL]" not in out
    assert code == 0


class Mac:
    """What doctor would find on a Mac: the app, and the answers of the commands
    its checks run there."""

    def __init__(self, app: Path) -> None:
        self.app = app
        self.replies: dict[str, str | None] = {
            "defaults": "1.4.0",
            "pgrep": "4242",
            "osascript": "1.4.0",
        }
        self.ran: list[list[str]] = []

    def programs(self) -> list[str]:
        return [argv[0] for argv in self.ran]


@pytest.fixture
def mac(machine: Machine, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Mac:
    found = Mac(tmp_path / "Applications" / "Ghostty.app")
    found.app.mkdir(parents=True)

    def run(argv: list[str]) -> str | None:
        found.ran.append(argv)
        return found.replies.get(argv[0])

    monkeypatch.setattr(doctor, "_run", run)
    monkeypatch.setattr(doctor, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(macos, "APP_PATHS", (tmp_path / "elsewhere.app", found.app))
    return found


def test_the_ghostty_app_and_applescript_on_macos(mac: Mac) -> None:
    found = {c.label: c for c in doctor.checks()}

    app, applescript = found["Ghostty.app"], found["AppleScript"]
    assert (app.status, app.detail) == (doctor.OK, f"{mac.app}, version 1.4.0")
    assert (applescript.status, applescript.detail) == (doctor.OK, "Ghostty answers")
    assert [argv[2] for argv in mac.ran if argv[0] == "defaults"] == [
        str(mac.app / "Contents/Info")
    ]
    assert not found.keys() & {"ghostty", "gdbus", "Ghostty on D-Bus"}


def test_no_ghostty_app_on_macos_fails_without_asking_further(
    mac: Mac, capsys: pytest.CaptureFixture[str]
) -> None:
    mac.app.rmdir()

    check = _check("Ghostty.app")
    code, out = _doctor(capsys)

    assert (check.status, check.detail) == (
        doctor.FAIL,
        "not found in /Applications or ~/Applications",
    )
    assert "AppleScript" not in out
    assert not {"defaults", "pgrep", "osascript"} & set(mac.programs())
    assert code == 1


def test_a_ghostty_app_too_old_for_applescript_fails(mac: Mac) -> None:
    mac.replies["defaults"] = "1.2.3"

    check = _check("Ghostty.app")

    assert check.status == doctor.FAIL
    assert check.detail == f"{mac.app}, version 1.2.3 (AppleScript needs 1.3+)"


def test_applescript_is_not_asked_while_ghostty_does_not_run(mac: Mac) -> None:
    mac.replies["pgrep"] = None

    check = _check("AppleScript")

    assert (check.status, check.detail) == (
        doctor.WARN,
        "Ghostty is not running: not checked",
    )
    # Asking would launch it.
    assert "osascript" not in mac.programs()


def test_automation_refused_on_macos_fails_with_where_to_allow_it(
    mac: Mac, capsys: pytest.CaptureFixture[str]
) -> None:
    mac.replies["osascript"] = None

    check = _check("AppleScript")
    code, _ = _doctor(capsys)

    assert check.status == doctor.FAIL
    assert "allow Automation for your terminal in System Settings" in check.detail
    assert code == 1
