from __future__ import annotations

import io
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from cc_tty import (
    accounts,
    attention,
    claude,
    procs,
    registry,
    restore,
    runs,
    selfcmd,
    sessions,
    terminals,
)
from cc_tty.cli import main
from cc_tty.terminals.ghostty import linux
from tests.conftest import write_transcript
from tests.test_delegate import _make_repo, _make_worktree, _write_live_session


@pytest.fixture(autouse=True)
def not_in_claude(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(procs, "find_claude_pid", lambda: None)


def _command_modules_after(argv: list[str]) -> tuple[str, set[str]]:
    """What `main(argv)` prints in a Python of its own, and the command modules that
    Python has loaded by then."""
    code = "\n".join(
        [
            f"import sys; sys.path.insert(0, {str(selfcmd.SRC)!r})",
            "from cc_tty.cli import main",
            "try:",
            f"    main({argv!r})",
            "except SystemExit:",
            "    pass",
            "print('\\nloaded:', *sorted(",
            "    m for m in sys.modules if m.startswith('cc_tty.commands.')))",
        ]
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    out, _, loaded = done.stdout.rpartition("\nloaded:")
    return out, set(loaded.split())


@pytest.mark.spawns
def test_help_imports_no_command() -> None:
    out, loaded = _command_modules_after(["restore", "--help"])

    assert "--target" in out
    assert not loaded


@pytest.mark.spawns
def test_runs_only_the_command_module() -> None:
    _, loaded = _command_modules_after(["ps", "--json"])

    assert loaded <= {"cc_tty.commands.ps", "cc_tty.commands._pick"}
    assert "cc_tty.commands.ps" in loaded


def test_ps_json_filters_by_repo(
    capsys: pytest.CaptureFixture[str], isolated_home: Path
) -> None:
    repo = _make_repo(isolated_home / "repo")
    other = _make_repo(isolated_home / "other")
    _write_live_session(isolated_home / ".claude", "s-repo", repo, name="repo")
    _write_live_session(isolated_home / ".claude", "s-other", other, name="other")

    assert main(["ps", "--repo", str(repo), "--json"]) == 0

    found = json.loads(capsys.readouterr().out)
    assert [s["name"] for s in found] == ["repo"]


def test_signal_reads_no_record(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_live_session(isolated_home / ".claude", "s1", isolated_home, name="api")
    registry.config_dirs()
    monkeypatch.setattr(registry, "all_records", lambda: pytest.fail("records read"))
    monkeypatch.setattr(
        registry.SessionRecord, "load", lambda path: pytest.fail("record read")
    )

    assert main(["signal", "working", "--session", "s1"]) == 0
    assert attention.recorded("s1") is not None


def test_ps_table(capsys: pytest.CaptureFixture[str], isolated_home: Path) -> None:
    repo = _make_repo(isolated_home / "repo")
    (repo / "src").mkdir()
    _write_live_session(isolated_home / ".claude", "abcdef123", repo / "src", "api")

    assert main(["ps"]) == 0

    out = capsys.readouterr().out.splitlines()
    assert out[0].split() == [
        "NAME", "AGENT", "ACCOUNT", "STATE", "TERMINAL", "PID", "SESSION", "WHERE"
    ]  # fmt: skip
    assert out[1].split()[:2] == ["api", "claude"]
    assert out[1].split()[3] == "-"
    assert out[1].split()[-1] == "repo/src"


class FakeBackend:
    name = "fake"

    def __init__(self, found: bool = True) -> None:
        self.found = found
        self.absent: str | None = None
        self.calls: list[tuple[str, object]] = []

    def available(self) -> bool:
        return self.absent is None

    def missing(self) -> str | None:
        return self.absent

    def open_tabs(self, commands: list[str], target: str) -> None:
        self.calls.append(("open_tabs", (commands, target)))

    def split(
        self, command: str, direction: str, beside: terminals.Beside | None = None
    ) -> None:
        self.calls.append(("split", (command, direction, beside)))

    def focus_caller(self) -> bool:
        self.calls.append(("focus_caller", None))
        return True

    def equalize_splits(self, beside: terminals.Beside) -> bool:
        self.calls.append(("equalize_splits", beside))
        return False

    def focus(self, session: object) -> bool:
        self.calls.append(("focus", session))
        return self.found

    def close(self, session: object, closing: Callable[[], None]) -> bool:
        self.calls.append(("close", session))
        if self.found:
            closing()
        return self.found

    def layout(self) -> list[list[str]]:
        return []


@pytest.fixture
def fake_backend(monkeypatch: pytest.MonkeyPatch) -> FakeBackend:
    backend = FakeBackend()
    monkeypatch.setattr(terminals, "backend", lambda: backend)
    return backend


def test_close_closes_the_terminal_and_marks_it_closed(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path, fake_backend: FakeBackend
) -> None:
    repo = _make_repo(isolated_home / "repo")
    _write_live_session(isolated_home / ".claude", "s1", repo, name="api")
    monkeypatch.setattr(os, "kill", lambda pid, sig: pytest.fail("no signal expected"))

    assert main(["close", "api"]) == 0

    assert [c[0] for c in fake_backend.calls] == ["close"]
    record = registry.get("s1")
    assert record is not None
    assert record.deliberately_ended
    assert registry.record_end({"session_id": "s1", "reason": "other"}) is not None
    assert registry.get("s1").end_reason == registry.CLOSED  # type: ignore[union-attr]
    assert restore.from_transcripts(0, [None]) == []


def test_close_stops_claude_when_no_terminal_is_found(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path, fake_backend: FakeBackend
) -> None:
    fake_backend.found = False
    repo = _make_repo(isolated_home / "repo")
    _write_live_session(isolated_home / ".claude", "s1", repo, name="api")
    killed: list[tuple[int, int]] = []
    monkeypatch.setattr(os, "kill", lambda pid, sig: killed.append((pid, sig)))

    assert main(["close", "api"]) == 0

    assert killed == [(os.getpid(), signal.SIGTERM)]


def test_close_records_the_end_before_the_terminal_goes(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path, fake_backend: FakeBackend
) -> None:
    repo = _make_repo(isolated_home / "repo")
    _write_live_session(isolated_home / ".claude", "s1", repo, name="api")
    recorded: list[str | None] = []

    def close(session: object, closing: Callable[[], None]) -> bool:
        closing()
        record = registry.get("s1")
        recorded.append(record.end_reason if record else None)
        return True

    monkeypatch.setattr(fake_backend, "close", close)

    assert main(["close", "api"]) == 0

    assert recorded == [registry.CLOSED]


def _failing_close(session: object, closing: Callable[[], None]) -> bool:
    raise terminals.Error("Ghostty's AppleScript failed: no answer")


def test_close_leaves_the_record_open_when_ghostty_fails(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    isolated_home: Path,
    fake_backend: FakeBackend,
) -> None:
    repo = _make_repo(isolated_home / "repo")
    _write_live_session(isolated_home / ".claude", "s1", repo, name="api")
    registry.SessionRecord(session_id="s1", cwd=str(repo)).save()
    monkeypatch.setattr(fake_backend, "close", _failing_close)
    monkeypatch.setattr(os, "kill", lambda pid, sig: pytest.fail("no signal expected"))

    assert main(["close", "api"]) == 1

    assert capsys.readouterr().err == (
        "cc-tty: Ghostty's AppleScript failed: no answer.\n"
    )
    record = registry.get("s1")
    assert record is not None
    assert (record.ended_at, record.end_reason) == (None, None)


def test_close_leaves_a_command_tab_open_when_ghostty_fails(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path, fake_backend: FakeBackend
) -> None:
    tab = runs.create("command", isolated_home, "npm run dev", "dev")
    tab.pid, tab.proc_start = os.getpid(), procs.proc_start(os.getpid())
    tab.save()
    monkeypatch.setattr(fake_backend, "close", _failing_close)
    monkeypatch.setattr(os, "kill", lambda pid, sig: pytest.fail("no signal expected"))

    assert main(["close", "dev"]) == 1

    assert tab.reload().running


def test_linux_close_kills_the_tab_then_claude(monkeypatch: pytest.MonkeyPatch) -> None:
    done: list[object] = []
    monkeypatch.setattr(os, "kill", lambda pid, sig: done.append((pid, sig)))
    monkeypatch.setattr(procs, "tab_processes", lambda pid: [101, 100])
    session = sessions.Session("s1", 42, "/repo", "api", None, None, "/repo", "0x1")

    assert linux.LinuxBackend().close(session, lambda: done.append("closing"))

    assert done == [
        "closing",
        (100, signal.SIGHUP),
        (101, signal.SIGHUP),
        (42, signal.SIGTERM),
    ]


def test_linux_close_goes_on_past_a_process_already_gone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    done: list[tuple[int, int]] = []

    def kill(pid: int, sig: int) -> None:
        if pid == 101:
            raise ProcessLookupError(pid)
        done.append((pid, sig))

    monkeypatch.setattr(os, "kill", kill)
    monkeypatch.setattr(procs, "tab_processes", lambda pid: [101, 100])
    session = sessions.Session("s1", 42, "/repo", "api", None, None, "/repo", "0x1")

    assert linux.LinuxBackend().close(session, lambda: None)

    assert done == [(100, signal.SIGHUP), (42, signal.SIGTERM)]


def test_linux_close_says_nothing_of_a_session_outside_ghostty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(procs, "tab_processes", lambda pid: [])
    session = sessions.Session("s1", 42, "/repo", "api", None, None, "/repo", None)

    assert not linux.LinuxBackend().close(session, lambda: pytest.fail("not found"))


def test_split_runs_a_named_session(
    capsys: pytest.CaptureFixture[str], isolated_home: Path, fake_backend: FakeBackend
) -> None:
    repo = _make_repo(isolated_home / "api")

    assert main(["split", "right", str(repo), "--prompt", "hi"]) == 0

    ((call, (command, direction, _)),) = fake_backend.calls  # type: ignore[misc]
    assert (call, direction) == ("split", "right")
    (record,) = runs.all_records()
    assert "exec-run" in command
    assert record.run_id in command
    assert (record.kind, record.name) == ("claude", "api")
    assert (record.command, record.prompt) == ("claude --name api", "hi")
    assert record.command_line == "claude --name api -- hi"


def test_a_prompt_given_as_one_argument_is_never_an_option(
    isolated_home: Path, fake_backend: FakeBackend
) -> None:
    repo = _make_repo(isolated_home / "api")

    assert main(["open-tab", str(repo), "--prompt=--name=x do it"]) == 0

    (record,) = runs.all_records()
    assert (record.kind, record.name) == ("claude", "api")
    assert record.command_line.endswith("--name api -- '--name=x do it'")


def test_the_session_handing_a_task_over_reaches_the_run_record(
    isolated_home: Path, fake_backend: FakeBackend
) -> None:
    repo = _make_repo(isolated_home / "api")

    argv = ["open-tab", str(repo), "--prompt=do it", "--handed-over-by", "web-id"]
    assert main(argv) == 0

    (record,) = runs.all_records()
    assert record.handed_over_by == "web-id"
    assert runs.command_env(record, {})[runs.HANDED_OVER_BY_ENV] == "web-id"


@pytest.mark.parametrize(("running", "name"), [([], "api"), (["api"], "api2")])
def test_a_tab_opened_for_a_hand_over_is_named_after_its_repository(
    isolated_home: Path, fake_backend: FakeBackend, running: list[str], name: str
) -> None:
    web = _make_repo(isolated_home / "web")
    repo = _make_repo(isolated_home / "api")
    _write_live_session(isolated_home / ".claude", "web-id", web, name="web")
    for other in running:
        _write_live_session(isolated_home / ".claude", other, repo, name=other)

    argv = ["open-tab", str(repo), "--prompt=do it", "--handed-over-by", "web-id"]
    assert main(argv) == 0

    (record,) = runs.all_records()
    assert record.name == name
    assert f"--name {name} " in record.command_line
    assert record.handed_over_by == "web-id"


@pytest.mark.parametrize("content", [[], ["--name=x"], ["--run=make"]])
def test_no_parent_goes_in_a_name_without_a_hand_over(
    isolated_home: Path,
    fake_backend: FakeBackend,
    capsys: pytest.CaptureFixture[str],
    content: list[str],
) -> None:
    repo = _make_repo(isolated_home / "api")

    assert main(["open-tab", str(repo), *content, "--parent-in-name"]) == 1

    assert "--parent-in-name requires --handed-over-by" in capsys.readouterr().err
    assert runs.all_records() == []


def test_a_tab_opened_for_a_hand_over_can_be_named_after_both_sessions(
    isolated_home: Path, fake_backend: FakeBackend
) -> None:
    web = _make_repo(isolated_home / "web")
    repo = _make_repo(isolated_home / "api")
    _write_live_session(isolated_home / ".claude", "web-id", web, name="web")

    argv = ["open-tab", str(repo), "--prompt=do it", "--handed-over-by", "web-id"]
    argv.append("--parent-in-name")
    assert main(argv) == 0

    (record,) = runs.all_records()
    assert record.name == "web > api"
    assert "--name 'web > api'" in record.command_line


def test_a_tab_a_session_with_remote_control_hands_work_to_starts_with_it(
    isolated_home: Path, fake_backend: FakeBackend
) -> None:
    web = _make_repo(isolated_home / "web")
    repo = _make_repo(isolated_home / "api")
    _write_live_session(
        isolated_home / ".claude", "web-id", web, name="web", remote_control=True
    )

    argv = ["open-tab", str(repo), "--prompt=do it", "--handed-over-by", "web-id"]
    argv.append("--parent-in-name")
    assert main(argv) == 0

    (record,) = runs.all_records()
    assert record.command.endswith("--name 'web > api' '--remote-control=web > api'")


@pytest.mark.parametrize("command", [["open-tab"], ["split", "right"]])
def test_a_session_opened_from_one_with_remote_control_starts_with_it(
    isolated_home: Path,
    fake_backend: FakeBackend,
    monkeypatch: pytest.MonkeyPatch,
    command: list[str],
) -> None:
    web = _make_repo(isolated_home / "web")
    repo = _make_repo(isolated_home / "api")
    _write_live_session(
        isolated_home / ".claude", "web-id", web, name="web", remote_control=True
    )
    monkeypatch.setattr(procs, "find_claude_pid", os.getpid)

    assert main([*command, str(repo)]) == 0

    (record,) = runs.all_records()
    assert record.command == "claude --name api --remote-control=api"


def test_open_tab_outside_any_session_starts_without_remote_control(
    isolated_home: Path, fake_backend: FakeBackend
) -> None:
    web = _make_repo(isolated_home / "web")
    repo = _make_repo(isolated_home / "api")
    _write_live_session(
        isolated_home / ".claude", "web-id", web, name="web", remote_control=True
    )

    assert main(["open-tab", str(repo)]) == 0

    (record,) = runs.all_records()
    assert record.command == "claude --name api"


def test_open_tabs_from_a_session_with_remote_control_starts_each_claude_with_it(
    isolated_home: Path, starting_backend: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    api, web = _make_repo(isolated_home / "api"), _make_repo(isolated_home / "web")
    _write_live_session(
        isolated_home / ".claude", "web-id", web, name="web", remote_control=True
    )
    monkeypatch.setattr(procs, "find_claude_pid", os.getpid)
    plan = isolated_home / "plan.json"
    plan.write_text(
        json.dumps(
            [
                {"dir": str(api), "panes": [{"run": "serve"}]},
                {"dir": str(web), "name": "front"},
                {"dir": str(web), "run": "npm run dev"},
            ]
        )
    )

    assert main(["open-tabs", str(plan)]) == 0

    commands = {r.name: r.command for r in runs.all_records()}
    assert commands == {
        "api": "claude --name api --remote-control=api",
        "front": "claude --name front --remote-control=front",
        "serve": "serve",
        "npm run dev": "npm run dev",
    }


def test_a_session_opened_from_one_without_remote_control_starts_without_it(
    isolated_home: Path, fake_backend: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    web = _make_repo(isolated_home / "web")
    repo = _make_repo(isolated_home / "api")
    _write_live_session(isolated_home / ".claude", "web-id", web, name="web")
    monkeypatch.setattr(procs, "find_claude_pid", os.getpid)

    argv = ["open-tab", str(repo), "--prompt=do it", "--handed-over-by", "web-id"]
    assert main(argv) == 0
    assert main(["open-tab", str(repo)]) == 0

    assert all("--remote-control" not in r.command for r in runs.all_records())


def test_a_hand_over_from_an_unnamed_session_takes_its_repository_name(
    isolated_home: Path, fake_backend: FakeBackend
) -> None:
    web = _make_repo(isolated_home / "web")
    repo = _make_repo(isolated_home / "api")
    _write_live_session(isolated_home / ".claude", "web-id", web / "src")
    _write_live_session(isolated_home / ".claude", "other", repo, name="web > api")

    argv = ["open-tab", str(repo), "--prompt=do it", "--handed-over-by", "web-id"]
    argv.append("--parent-in-name")
    assert main(argv) == 0

    (record,) = runs.all_records()
    assert record.name == "web > api2"


def test_a_hand_over_on_its_own_repository_takes_the_repository_name(
    isolated_home: Path, fake_backend: FakeBackend
) -> None:
    repo = _make_repo(isolated_home / "op")
    _write_live_session(isolated_home / ".claude", "op-id", repo / "src", name="op")

    argv = ["open-tab", str(repo), "--prompt=do it", "--handed-over-by", "op-id"]
    argv.append("--parent-in-name")
    assert main(argv) == 0

    (record,) = runs.all_records()
    assert record.name == "op2"
    assert "--name op2" in record.command_line


def test_a_hand_over_on_its_own_repository_takes_a_free_repository_name(
    isolated_home: Path, fake_backend: FakeBackend
) -> None:
    repo = _make_repo(isolated_home / "op")
    _write_live_session(isolated_home / ".claude", "op-id", repo, name="fix the build")

    argv = ["open-tab", str(repo), "--prompt=do it", "--handed-over-by", "op-id"]
    argv.append("--parent-in-name")
    assert main(argv) == 0

    (record,) = runs.all_records()
    assert record.name == "op"


def test_a_hand_over_from_a_worktree_of_the_repository_takes_no_prefix(
    isolated_home: Path, fake_backend: FakeBackend
) -> None:
    repo = _make_repo(isolated_home / "op")
    worktree = _make_worktree(repo, isolated_home / "op-feature", "feature")
    _write_live_session(isolated_home / ".claude", "wt-id", worktree, name="feature")

    argv = ["open-tab", str(repo), "--prompt=do it", "--handed-over-by", "wt-id"]
    argv.append("--parent-in-name")
    assert main(argv) == 0

    (record,) = runs.all_records()
    assert record.name == "op"


def test_a_hand_over_between_repositories_of_the_same_name_keeps_the_prefix(
    isolated_home: Path, fake_backend: FakeBackend
) -> None:
    mine = _make_repo(isolated_home / "mine" / "op")
    theirs = _make_repo(isolated_home / "theirs" / "op")
    _write_live_session(isolated_home / ".claude", "op-id", mine, name="op")

    argv = ["open-tab", str(theirs), "--prompt=do it", "--handed-over-by", "op-id"]
    argv.append("--parent-in-name")
    assert main(argv) == 0

    (record,) = runs.all_records()
    assert record.name == "op > op"


def test_a_hand_over_from_a_session_no_longer_running_names_the_tab_after_its_repo(
    isolated_home: Path, fake_backend: FakeBackend
) -> None:
    repo = _make_repo(isolated_home / "api")

    argv = ["open-tab", str(repo), "--prompt=do it", "--handed-over-by", "gone-id"]
    argv.append("--parent-in-name")
    assert main(argv) == 0

    (record,) = runs.all_records()
    assert record.name == "api"
    assert "--remote-control" not in record.command


def test_a_command_tab_runs_on_the_account_a_new_terminal_there_picks(
    isolated_home: Path, fake_backend: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The session opening it runs on another account than the terminal's default:
    # the tab gets the terminal's environment, not the session's.
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/cfg/work")
    monkeypatch.setattr(accounts, "new_terminal_config_dir", lambda d: "/cfg/work")
    repo = _make_repo(isolated_home / "api")

    assert main(["open-tab", str(repo), "--run=claude"]) == 0

    (record,) = runs.all_records()
    terminal = {"CLAUDE_CONFIG_DIR": "/cfg/perso", "PATH": "/bin"}
    env = runs.command_env(record, terminal)
    assert env["CLAUDE_CONFIG_DIR"] == "/cfg/work"
    assert env["PATH"] == "/bin"


def test_a_command_tab_keeps_this_account_when_asked(
    isolated_home: Path, fake_backend: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CC_TTY_SAME_ACCOUNT", "1")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/cfg/work")
    monkeypatch.setattr(accounts, "new_terminal_config_dir", lambda d: "/cfg/perso")
    repo = _make_repo(isolated_home / "api")

    assert main(["open-tab", str(repo), "--run=claude"]) == 0

    (record,) = runs.all_records()
    assert runs.command_env(record, {})["CLAUDE_CONFIG_DIR"] == "/cfg/work"


def test_a_command_tab_kept_on_the_default_account_drops_the_terminal_s(
    isolated_home: Path, fake_backend: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CC_TTY_SAME_ACCOUNT", "1")
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    repo = _make_repo(isolated_home / "api")

    assert main(["open-tab", str(repo), "--run=claude"]) == 0

    (record,) = runs.all_records()
    env = runs.command_env(record, {"CLAUDE_CONFIG_DIR": "/cfg/perso"})
    assert "CLAUDE_CONFIG_DIR" not in env
    assert env[claude.RUN_DEFAULT_ENV] == "1"


def test_a_command_tab_no_account_switcher_pins_is_left_as_it_is(
    isolated_home: Path, fake_backend: FakeBackend
) -> None:
    repo = _make_repo(isolated_home / "api")

    assert main(["open-tab", str(repo), "--run=npm run dev"]) == 0

    (record,) = runs.all_records()
    terminal = {"CLAUDE_CONFIG_DIR": "/cfg/perso"}
    assert runs.command_env(record, terminal)["CLAUDE_CONFIG_DIR"] == "/cfg/perso"


def test_a_tab_no_session_handed_over_has_no_reporting_target(
    isolated_home: Path, fake_backend: FakeBackend
) -> None:
    repo = _make_repo(isolated_home / "api")

    assert main(["open-tab", str(repo), "--prompt=do it"]) == 0

    (record,) = runs.all_records()
    assert record.handed_over_by is None
    assert runs.HANDED_OVER_BY_ENV not in runs.command_env(record, {})


@pytest.mark.parametrize(
    ("flags", "target"), [([], "current-window"), (["--window"], "new-window")]
)
def test_open_tab_target(
    isolated_home: Path, fake_backend: FakeBackend, flags: list[str], target: str
) -> None:
    repo = _make_repo(isolated_home / "api")

    assert main(["open-tab", str(repo), *flags]) == 0

    ((call, (_, opened_in)),) = [
        c for c in fake_backend.calls if c[0] != "focus_caller"
    ]  # type: ignore[misc]
    assert (call, opened_in) == ("open_tabs", target)
    focused = [c for c in fake_backend.calls if c[0] == "focus_caller"]
    assert bool(focused) == (target == "current-window")


def _unresponsive(*args: object) -> None:
    raise terminals.Unresponsive(
        "Ghostty did not answer Ghostty's split-right within 5 s"
    )


@pytest.mark.parametrize("command", ["split", "open-tab"])
def test_an_unresponsive_ghostty_is_one_line_and_closes_the_record(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    isolated_home: Path,
    fake_backend: FakeBackend,
    command: str,
) -> None:
    repo = _make_repo(isolated_home / "api")
    monkeypatch.setattr(fake_backend, "split", _unresponsive)
    monkeypatch.setattr(fake_backend, "open_tabs", _unresponsive)
    where = ["right", str(repo)] if command == "split" else [str(repo)]

    assert main([command, *where]) == 1

    err = capsys.readouterr().err
    assert err == "cc-tty: Ghostty did not answer Ghostty's split-right within 5 s.\n"
    (record,) = runs.all_records()
    assert record.end_reason == registry.CLOSED


def test_open_tab_gives_up_on_a_lock_held_too_long(
    capsys: pytest.CaptureFixture[str],
    isolated_home: Path,
    fake_backend: FakeBackend,
    fake_clock: Any,
) -> None:
    from cc_tty import locks
    from cc_tty.commands import open_tab

    repo = _make_repo(isolated_home / "api")

    with locks.exclusive(registry.state_dir() / "open-tab.lock", 0):
        assert main(["open-tab", str(repo)]) == 1

    assert fake_backend.calls == []
    assert "another tab is still opening" in capsys.readouterr().err
    assert fake_clock.slept == pytest.approx(open_tab.OPENING_LOCK_TIMEOUT, abs=0.2)
    (record,) = runs.all_records()
    assert record.end_reason == registry.CLOSED


DEAD_PID = 2**22 + 1


def _interrupted(home: Path) -> None:
    """A command tab and a session of another tab, both taken down just now."""
    tab = runs.create("command", home, "npm run dev", "dev")
    tab.pid, tab.ended_at, tab.end_reason = DEAD_PID, time.time(), runs.INTERRUPTED
    tab.save()
    registry.SessionRecord(
        session_id="s1",
        cwd=str(home),
        claude_pid=DEAD_PID,
        started_at=time.time() - 60,
        ended_at=time.time(),
        end_reason=registry.SIGNALLED,
    ).save()


def _restore(backend: FakeBackend) -> list[str]:
    """What a restore opens."""
    before = len(backend.calls)
    assert main(["restore", "--target", "new-window"]) == 0
    opened = [call for name, call in backend.calls[before:] if name == "open_tabs"]
    return [command for commands, _ in opened for command in commands]  # type: ignore[misc]


def _crash_once_started() -> None:
    """Every tab's launcher started, then a signal took them down again."""
    for record in runs.all_records():
        record.pid, record.ended_at = DEAD_PID, time.time()
        record.end_reason = runs.INTERRUPTED
        record.save()


def test_a_session_named_after_its_parent_too_is_restored_under_that_name(
    isolated_home: Path, fake_backend: FakeBackend
) -> None:
    repo = _make_repo(isolated_home / "api")
    write_transcript(isolated_home / ".claude", "s1", str(repo), title="web > api")
    registry.SessionRecord(
        session_id="s1",
        cwd=str(repo),
        claude_pid=DEAD_PID,
        started_at=time.time() - 60,
        ended_at=time.time(),
        end_reason=registry.SIGNALLED,
    ).save()

    assert len(_restore(fake_backend)) == 1

    (record,) = runs.all_records()
    assert (record.session_id, record.name) == ("s1", "web > api")


def test_a_second_restore_before_the_tabs_started_restores_nothing(
    capsys: pytest.CaptureFixture[str], isolated_home: Path, fake_backend: FakeBackend
) -> None:
    _interrupted(isolated_home)

    assert len(_restore(fake_backend)) == 2
    capsys.readouterr()

    assert _restore(fake_backend) == []
    assert "No interrupted session to restore." in capsys.readouterr().out
    assert main(["list"]) == 0
    assert "No interrupted session found." in capsys.readouterr().out


def test_tabs_restored_then_taken_down_again_are_restored(
    isolated_home: Path, fake_backend: FakeBackend
) -> None:
    _interrupted(isolated_home)
    first = _restore(fake_backend)
    _crash_once_started()

    assert sorted(_restore(fake_backend)) == sorted(first)


def test_tabs_restored_that_never_started_are_restored_after_a_while(
    isolated_home: Path, fake_backend: FakeBackend
) -> None:
    _interrupted(isolated_home)
    first = _restore(fake_backend)
    for record in runs.all_records():
        assert record.restored_at is not None
        record.restored_at -= runs.RESTORE_START_SECONDS
        record.save()

    assert len(_restore(fake_backend)) == len(first)


def test_tabs_ghostty_failed_to_open_are_restored_at_the_next_try(
    capsys: pytest.CaptureFixture[str],
    isolated_home: Path,
    fake_backend: FakeBackend,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _interrupted(isolated_home)

    def unresponsive(commands: list[str], target: str) -> None:
        raise terminals.Error("ghostty +new-window did not answer")

    with monkeypatch.context() as patched:
        patched.setattr(fake_backend, "open_tabs", unresponsive)
        assert main(["restore", "--target", "new-window"]) == 1
    assert "did not answer" in capsys.readouterr().err

    assert len(_restore(fake_backend)) == 2


def test_restore_gives_up_on_another_restore_running_too_long(
    capsys: pytest.CaptureFixture[str],
    isolated_home: Path,
    fake_backend: FakeBackend,
    fake_clock: Any,
) -> None:
    from cc_tty import locks
    from cc_tty.commands import restore as restore_command

    _interrupted(isolated_home)

    with locks.exclusive(registry.state_dir() / "restore.lock", 0):
        assert main(["restore", "--target", "new-window"]) == 1

    assert fake_backend.calls == []
    assert "another restore is still running" in capsys.readouterr().err
    assert fake_clock.slept == pytest.approx(restore_command.LOCK_TIMEOUT, abs=0.2)


def _hook_input(monkeypatch: pytest.MonkeyPatch, cwd: Path) -> None:
    hook_input = {"session_id": "s1", "cwd": str(cwd)}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(hook_input)))


def _in_ghostty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GHOSTTY_SURFACE_ID", "0x10")
    monkeypatch.setenv("TERM_PROGRAM", "ghostty")


@pytest.mark.skipif(sys.platform == "darwin", reason="Linux's pane config")
def test_the_session_start_hook_includes_the_pane_config_in_ghostty(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> None:
    _in_ghostty(monkeypatch)
    _hook_input(monkeypatch, isolated_home)

    assert main(["hook", "session-start"]) == 0

    assert linux.pane_config_included()
    assert linux.pane_config().read_text() == linux.PANE_CONFIG_IDLE


@pytest.mark.skipif(sys.platform == "darwin", reason="Linux's pane config")
def test_the_session_start_hook_leaves_ghosttys_config_alone_elsewhere(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> None:
    monkeypatch.setenv("TERM_PROGRAM", "vscode")
    _hook_input(monkeypatch, isolated_home)

    assert main(["hook", "session-start"]) == 0

    assert not any(p.exists() for p in linux.ghostty_config_files())


@pytest.mark.skipif(sys.platform == "darwin", reason="Linux's pane config")
def test_the_session_start_hook_repairs_the_pane_config(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> None:
    _in_ghostty(monkeypatch)
    linux.include_pane_config()
    linux.pane_config().write_text(f"{linux.PANE_CONFIG_IDLE}command = /bin/sh x\n")
    monkeypatch.setattr(linux, "terminal_pid", lambda: None)
    _hook_input(monkeypatch, isolated_home)

    assert main(["hook", "session-start"]) == 0

    assert linux.pane_config().read_text() == linux.PANE_CONFIG_IDLE


@pytest.mark.skipif(sys.platform == "darwin", reason="Linux's pane config")
def test_the_session_start_hook_survives_a_failed_repair(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> None:
    def broken() -> bool:
        raise OSError("read-only file system")

    _in_ghostty(monkeypatch)
    monkeypatch.setattr(linux, "repair_pane_config", broken)
    _hook_input(monkeypatch, isolated_home)

    assert main(["hook", "session-start"]) == 0
    assert registry.get("s1") is not None


def _open_commands(repo: Path, plan: Path) -> list[list[str]]:
    plan.write_text(json.dumps([{"dir": str(repo)}]))
    return [
        ["open-tab", str(repo)],
        ["open-tab", str(repo), "--run", "npm run dev"],
        ["open-tabs", str(plan)],
        ["split", "right", str(repo), "--run", "npm run dev"],
    ]


def test_without_ghostty_opening_fails_in_one_line(
    capsys: pytest.CaptureFixture[str], isolated_home: Path, fake_backend: FakeBackend
) -> None:
    repo = _make_repo(isolated_home / "api")
    fake_backend.absent = "gdbus not found"

    for argv in _open_commands(repo, isolated_home / "plan.json"):
        assert main(argv) == 1, argv

        assert capsys.readouterr() == (
            "",
            "cc-tty: the terminal cannot be driven here: gdbus not found\n",
        )
    assert fake_backend.calls == []
    assert runs.all_records() == []
    assert not (registry.state_dir() / "runs").exists()


@pytest.mark.parametrize("absent", [None, "ghostty not found"])
def test_dry_run_prints_the_plan_whether_ghostty_can_be_driven_or_not(
    capsys: pytest.CaptureFixture[str],
    isolated_home: Path,
    fake_backend: FakeBackend,
    absent: str | None,
) -> None:
    repo = _make_repo(isolated_home / "api")
    fake_backend.absent = absent

    for argv in _open_commands(repo, isolated_home / "plan.json"):
        assert main([*argv, "--dry-run"]) == 0, argv

        captured = capsys.readouterr()
        assert captured.out.startswith(f"cd {repo} && ")
        assert captured.err == ""
    assert fake_backend.calls == []
    assert runs.all_records() == []


def test_close_unknown_session(isolated_home: Path) -> None:
    assert main(["close", "nope"]) == 1


def test_focus_fails_without_terminal(
    isolated_home: Path, fake_backend: FakeBackend
) -> None:
    fake_backend.found = False
    repo = _make_repo(isolated_home / "repo")
    _write_live_session(isolated_home / ".claude", "s1", repo, name="api")

    assert main(["focus", "api"]) == 1


def test_open_tab_opens_its_pane_once_the_tab_started(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path, fake_backend: FakeBackend
) -> None:
    repo = _make_repo(isolated_home / "api")

    def start_tab(commands: list[str], target: str) -> None:
        fake_backend.calls.append(("open_tabs", (commands, target)))
        (tab,) = [r for r in runs.all_records() if r.kind == "claude"]
        tab.pid, tab.terminal_id = os.getpid(), "0x2a"
        tab.save()

    monkeypatch.setattr(fake_backend, "open_tabs", start_tab)

    assert (
        main(
            [
                "open-tab",
                str(repo),
                "--pane-run",
                "npm run dev",
                "--pane-name",
                "api-server",
            ]
        )
        == 0
    )

    assert [c[0] for c in fake_backend.calls] == ["focus_caller", "open_tabs", "split"]
    command, direction, beside = fake_backend.calls[2][1]  # type: ignore[misc]
    assert direction == "right"
    assert beside == terminals.Beside("0x2a", "api")
    (pane,) = [r for r in runs.all_records() if r.kind == "command"]
    assert pane.name == "api-server"
    assert pane.cwd == str(repo)
    assert pane.run_id in command


def test_open_tab_gives_up_on_the_pane_when_the_tab_never_starts(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path, fake_backend: FakeBackend
) -> None:
    repo = _make_repo(isolated_home / "api")
    monkeypatch.setattr("cc_tty.commands.open_tab.TAB_START_TIMEOUT", 0.2)

    assert main(["open-tab", str(repo), "--pane-run", "npm run dev"]) == 1

    assert [c[0] for c in fake_backend.calls] == ["focus_caller", "open_tabs"]
    (pane,) = [r for r in runs.all_records() if r.kind == "command"]
    assert pane.end_reason == registry.CLOSED


def _start(record: runs.RunRecord, surface: str) -> None:
    record.pid, record.terminal_id = os.getpid(), surface
    record.save()


def test_open_tab_opens_its_panes_in_turn_each_beside_the_previous(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path, fake_backend: FakeBackend
) -> None:
    repo = _make_repo(isolated_home / "api")
    opened = iter(["0x1", "0x2", "0x3"])

    def start(command: str) -> None:
        (record,) = [r for r in runs.all_records() if r.run_id in command]
        _start(record, next(opened))

    monkeypatch.setattr(
        fake_backend, "open_tabs", lambda commands, target: start(commands[0])
    )
    real_split = fake_backend.split

    def split(command: str, direction: str, beside: object = None) -> None:
        real_split(command, direction, beside)  # type: ignore[arg-type]
        start(command)

    monkeypatch.setattr(fake_backend, "split", split)

    argv = ["open-tab", str(repo), "--pane-run", "serve", "--pane-direction", "down"]
    argv += ["--pane-name", "api-server", "--pane-run", "tail -f log"]
    assert main(argv) == 0

    splits = [args for call, args in fake_backend.calls if call == "split"]
    assert [(d, b) for _, d, b in splits] == [  # type: ignore[misc]
        ("down", terminals.Beside("0x1", "api")),
        ("down", terminals.Beside("0x2", "api-server")),
    ]
    names = {r.name for r in runs.all_records() if r.kind == "command"}
    assert names == {"api-server", "tail -f log"}


def _open_tab_with_panes(
    monkeypatch: pytest.MonkeyPatch, fake_backend: FakeBackend, repo: Path
) -> int:
    """`open-tab` with two panes, each terminal starting as it opens."""

    def start(command: str) -> None:
        (record,) = [r for r in runs.all_records() if r.run_id in command]
        _start(record, "0x1")

    monkeypatch.setattr(
        fake_backend, "open_tabs", lambda commands, target: start(commands[0])
    )
    real_split = fake_backend.split

    def split(command: str, direction: str, beside: object = None) -> None:
        real_split(command, direction, beside)  # type: ignore[arg-type]
        start(command)

    monkeypatch.setattr(fake_backend, "split", split)
    argv = ["open-tab", str(repo), "--pane-run", "serve", "--pane-run", "tail -f log"]
    return main(argv)


def test_panes_whose_sizes_cannot_be_evened_out_stay_open(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path, fake_backend: FakeBackend
) -> None:
    def no_answer(beside: terminals.Beside) -> bool:
        raise terminals.Unresponsive("Ghostty did not answer AppleScript within 30 s")

    monkeypatch.setattr(fake_backend, "equalize_splits", no_answer)

    assert _open_tab_with_panes(monkeypatch, fake_backend, isolated_home) == 0

    assert [r.end_reason for r in runs.all_records()] == [None, None, None]


def test_a_pane_that_never_runs_its_command_is_closed_with_those_after_it(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    isolated_home: Path,
    fake_backend: FakeBackend,
) -> None:
    def start_tab(commands: list[str], target: str) -> None:
        (record,) = [r for r in runs.all_records() if r.run_id in commands[0]]
        _start(record, "0x1")

    def never_started(command: str, direction: str, beside: object = None) -> None:
        raise terminals.Error("no pane ran the command within 10 s of the split")

    monkeypatch.setattr(fake_backend, "open_tabs", start_tab)
    monkeypatch.setattr(fake_backend, "split", never_started)
    repo = _make_repo(isolated_home / "api")

    argv = ["open-tab", str(repo), "--pane-run", "serve", "--pane-run", "tail -f log"]
    assert main(argv) == 1

    assert capsys.readouterr().err == (
        "cc-tty: no pane ran the command within 10 s of the split.\n"
    )
    ended = {r.kind: r.end_reason for r in runs.all_records()}
    assert ended == {"claude": None, "command": registry.CLOSED}
    assert len(runs.all_records()) == 3


def test_open_tab_refuses_a_pane_option_before_any_pane(
    isolated_home: Path, fake_backend: FakeBackend
) -> None:
    repo = _make_repo(isolated_home / "api")

    argv = ["open-tab", str(repo), "--pane-direction", "down", "--pane-run", "serve"]
    assert main(argv) == 1
    assert fake_backend.calls == []


@pytest.fixture
def starting_backend(
    monkeypatch: pytest.MonkeyPatch, fake_backend: FakeBackend
) -> FakeBackend:
    """Each tab or pane it opens starts at once, with the next surface id."""
    surfaces = (f"0x{n}" for n in range(1, 100))

    def start(command: str) -> None:
        (record,) = [r for r in runs.all_records() if r.run_id in command]
        _start(record, next(surfaces))

    def open_tabs(commands: list[str], target: str) -> None:
        fake_backend.calls.append(("open_tabs", (commands, target)))
        start(commands[0])

    def split(command: str, direction: str, beside: object = None) -> None:
        fake_backend.calls.append(("split", (command, direction, beside)))
        start(command)

    monkeypatch.setattr(fake_backend, "open_tabs", open_tabs)
    monkeypatch.setattr(fake_backend, "split", split)
    return fake_backend


def test_open_tabs_opens_each_tab_complete_in_turn(
    isolated_home: Path, starting_backend: FakeBackend
) -> None:
    api, web = _make_repo(isolated_home / "api"), _make_repo(isolated_home / "web")
    plan = isolated_home / "plan.json"
    plan.write_text(
        json.dumps(
            {
                "window": True,
                "tabs": [
                    {
                        "dir": str(api),
                        "panes": [
                            {"run": "serve", "name": "api-server", "direction": "down"},
                            {"run": "tail -f log", "name": "api-logs"},
                        ],
                    },
                    {"dir": str(web), "panes": [{"run": "npm run dev"}]},
                    {"dir": str(web)},
                ],
            }
        )
    )

    assert main(["open-tabs", str(plan)]) == 0

    steps = []
    for call, args in starting_backend.calls:
        if call == "open_tabs":
            steps.append(("tab", args[1]))  # type: ignore[index]
        elif call == "split":
            steps.append((args[1], args[2].title))  # type: ignore[index, union-attr]
        elif call == "focus_caller":
            steps.append((call, None))  # type: ignore[arg-type]
        else:
            steps.append((call, args.title))  # type: ignore[attr-defined]
    assert steps == [
        ("tab", "new-window"),
        ("down", "api"),
        ("down", "api-server"),
        ("equalize_splits", "api"),
        ("tab", "current-window"),
        ("right", "web"),
        ("tab", "current-window"),
        ("focus_caller", None),
    ]
    claude_names = [r.name for r in runs.all_records() if r.kind == "claude"]
    assert sorted(claude_names) == ["api", "web", "web2"]


def test_open_tabs_brings_the_caller_back_before_the_first_tab_only(
    isolated_home: Path, starting_backend: FakeBackend
) -> None:
    api, web = _make_repo(isolated_home / "api"), _make_repo(isolated_home / "web")
    plan = isolated_home / "plan.json"
    plan.write_text(json.dumps([{"dir": str(api)}, {"dir": str(web)}]))

    assert main(["open-tabs", str(plan)]) == 0

    # Each tab opens after the focused one: the previous tab, in order.
    assert [c[0] for c in starting_backend.calls] == [
        "focus_caller",
        "open_tabs",
        "open_tabs",
        "focus_caller",
    ]


@pytest.mark.parametrize(
    ("plan", "error"),
    [
        ("[]", "non-empty list"),
        ('[{"dir": "/nowhere"}]', "not a directory"),
        ('[{"panes": [{"name": "x"}]}]', "`run` is required"),
        ('[{"panes": [{"run": "x", "direction": "diagonal"}]}]', "unknown direction"),
        ('[{"prompt": "a", "run": "b"}]', "exclude each other"),
        ('[{"colour": "red"}]', "unknown key"),
    ],
)
def test_open_tabs_checks_the_whole_plan_first(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    isolated_home: Path,
    starting_backend: FakeBackend,
    plan: str,
    error: str,
) -> None:
    monkeypatch.chdir(isolated_home)
    monkeypatch.setattr(sys, "stdin", io.StringIO(plan))

    assert main(["open-tabs", "-"]) == 1

    assert error in capsys.readouterr().err
    assert starting_backend.calls == []
    assert runs.all_records() == []


def test_open_tab_splits_the_tab_terminal_on_both_sides(
    isolated_home: Path, starting_backend: FakeBackend
) -> None:
    repo = _make_repo(isolated_home / "api")

    argv = ["open-tab", str(repo), "--pane-run", "serve", "--pane-name", "server"]
    argv += ["--pane-direction", "left", "--pane-beside", "tab"]
    argv += ["--pane-run", "tail -f log", "--pane-direction", "right"]
    argv += [
        "--pane-run",
        "htop",
        "--pane-direction",
        "down",
        "--pane-beside",
        "server",
    ]
    assert main(argv) == 0

    splits = [args for call, args in starting_backend.calls if call == "split"]
    assert [(d, b.title) for _, d, b in splits] == [  # type: ignore[misc, union-attr]
        ("left", "api"),
        ("right", "api"),
        ("down", "server"),
    ]


@pytest.mark.parametrize(
    ("extra", "error"),
    [
        (["--pane-beside", "nowhere"], "neither `tab`, `previous` nor an earlier"),
        (["--pane-name", "tab"], "reserved"),
        (["--pane-beside", "tab", "--pane-beside", "tab"], "given twice"),
    ],
)
def test_open_tab_checks_where_panes_go_before_opening(
    capsys: pytest.CaptureFixture[str],
    isolated_home: Path,
    starting_backend: FakeBackend,
    extra: list[str],
    error: str,
) -> None:
    repo = _make_repo(isolated_home / "api")

    assert main(["open-tab", str(repo), "--pane-run", "serve", *extra]) == 1

    assert error in capsys.readouterr().err
    assert starting_backend.calls == []
    assert runs.all_records() == []


def test_next_brings_up_a_question_before_a_finished_turn(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    isolated_home: Path,
    fake_backend: FakeBackend,
) -> None:
    repo = _make_repo(isolated_home / "repo")
    config = isolated_home / ".claude"
    for session_id, name in (("s-done", "web"), ("s-ask", "api"), ("s-busy", "docs")):
        _write_live_session(config, session_id, repo, name=name)
    monkeypatch.setattr(
        procs,
        "environ_var",
        lambda pid, var: "1a2b" if var == "GHOSTTY_SURFACE_ID" else None,
    )
    attention.record("s-done", attention.DONE)
    attention.record("s-ask", attention.WAITING)
    attention.record("s-busy", attention.WORKING)

    assert main(["next"]) == 0

    (call,) = fake_backend.calls
    assert call[0] == "focus"
    assert isinstance(call[1], sessions.Session)
    assert call[1].name == "api"
    assert "'api' waits for your answer" in capsys.readouterr().out


def test_next_says_when_no_session_waits(
    capsys: pytest.CaptureFixture[str], isolated_home: Path, fake_backend: FakeBackend
) -> None:
    _write_live_session(isolated_home / ".claude", "s1", isolated_home, name="api")

    assert main(["next"]) == 0

    assert fake_backend.calls == []
    assert "No session is waiting for you." in capsys.readouterr().out


FAKE_SERVER = (
    "if 'app-server' in sys.argv:\n"
    "    for line in sys.stdin:\n"
    "        msg = json.loads(line)\n"
    "        with open('rpc','a') as f: f.write(line)\n"
    "        if 'id' in msg:\n"
    "            result={'thread':{'id':'00000000-0000-0000-0000-000000000001'}}\n"
    "            print(json.dumps({'id':msg['id'],'result':result}),flush=True)\n"
    "    sys.exit()\n"
)


@pytest.mark.spawns
def test_codex_launch_in_each_repo_with_literal_prompt(
    isolated_home: Path,
    fake_backend: FakeBackend,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from tests.test_runs import _launch

    binary = isolated_home / "with spaces" / "codex"
    binary.parent.mkdir()
    binary.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n" + FAKE_SERVER + "with open('result', 'w') as f:\n"
        "    json.dump([os.getcwd(), os.environ['CODEX_HOME'], "
        "os.environ['CC_TTY_RUN_ID'], sys.argv[1:]], f)\n"
    )
    binary.chmod(0o700)
    monkeypatch.setenv("PATH", str(binary.parent))
    home = str(isolated_home / "private home")
    monkeypatch.setenv("CODEX_HOME", home)
    prompt = "--help 'quote' \"double\" $(touch surprise) `pwd`\nline two"
    repos = [_make_repo(isolated_home / n) for n in ("web api", "ui")]
    plan = isolated_home / "plan.json"
    plan.write_text(json.dumps([{"dir": str(d), "prompt": prompt} for d in repos]))
    assert main(["open-tabs", str(plan), "--agent", "codex"]) == 0
    assert [c[0] for c in fake_backend.calls].count("open_tabs") == 2
    assert "surprise" not in repr(fake_backend.calls) + capsys.readouterr().out
    monkeypatch.delenv("CODEX_HOME")
    records = runs.all_records()
    assert sorted(Path(r.cwd) for r in records) == sorted(repos)
    for record in records:
        assert record.kind == "codex"
        assert "surprise" not in record.command
        assert _launch(record).wait(timeout=10) == 0
        assert json.loads((Path(record.cwd) / "result").read_text()) == [
            record.cwd,
            home,
            record.run_id,
            [
                "--no-daemon",
                "-c",
                'tui.terminal_title=["spinner","thread-name"]',
                "resume",
                "00000000-0000-0000-0000-000000000001",
                "--",
                prompt,
            ],
        ]
        rpc = (Path(record.cwd) / "rpc").read_text()
        assert "surprise" not in rpc
        messages = [json.loads(line) for line in rpc.splitlines()]
        assert [m["method"] for m in messages] == [
            "initialize",
            "initialized",
            "thread/start",
            "thread/name/set",
        ]
        assert messages[-1]["params"] == {
            "threadId": "00000000-0000-0000-0000-000000000001",
            "name": record.name,
        }
        assert not (Path(record.cwd) / "surprise").exists()
        assert record.reload().prompt is None
        runs.mark_closed(record)
    assert restore.from_runs(0, closed=True) == []


def test_codex_missing_aborts_whole_plan(
    isolated_home: Path,
    fake_backend: FakeBackend,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("PATH", str(isolated_home))
    plan = isolated_home / "plan.json"
    plan.write_text('[{"run":"serve"},{"agent":"codex"}]')
    for args in [["open-tabs", str(plan)], ["open-tab", "--agent", "codex"]]:
        assert main(args) == 1
        assert "Install Codex CLI" in capsys.readouterr().err
        assert fake_backend.calls == []
        assert runs.all_records() == []


def test_codex_choice_and_claude_default(
    isolated_home: Path,
    fake_backend: FakeBackend,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    binary = isolated_home / "codex"
    binary.touch(mode=0o700)
    monkeypatch.setenv("PATH", str(isolated_home))
    plan = isolated_home / "plan.json"
    plan.write_text('[{"name":"old"},{"name":"new","agent":"codex"},{"run":"serve"}]')
    assert main(["open-tab", "--agent", "codex", "--dry-run", "--prompt=--secret"]) == 0
    out = capsys.readouterr().out
    assert "--no-daemon" in out
    assert "secret" not in out
    assert runs.all_records() == []
    assert not fake_backend.calls
    assert main(["open-tabs", str(plan)]) == 0
    assert {r.name: r.command for r in runs.all_records()} == {
        "old": "claude --name old",
        "new": f"{binary} --no-daemon",
        "serve": "serve",
    }
    assert main(["open-tab", "--agent", "codex", "--name", "extra"]) == 0
    assert any(r.name == "extra" and r.kind == "codex" for r in runs.all_records())


def test_codex_rejects_conflicting_options(
    isolated_home: Path,
    fake_backend: FakeBackend,
) -> None:
    plan = isolated_home / "plan.json"
    for tab in (
        {"agent": "codex", "run": "serve"},
        {"agent": "other"},
        {"agent": "codex", "account": "work"},
    ):
        plan.write_text(json.dumps([{}, tab]))
        assert main(["open-tabs", str(plan)]) == 1
    for option in ("--run", "--handed-over-by"):
        assert main(["open-tab", "--agent", "codex", option, "value"]) == 1
    assert not fake_backend.calls
    assert not runs.all_records()


@pytest.mark.spawns
def test_codex_npm_runtime_survives_terminal_path_change(
    isolated_home: Path,
    fake_backend: FakeBackend,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.test_runs import _launch

    node = isolated_home / "node"
    node.write_text(
        f"#!{sys.executable}\nimport json,sys\n"
        + FAKE_SERVER
        + "with open('result','w') as f: f.write('\\n'.join(sys.argv[1:]))\n"
    )
    node.chmod(0o700)
    codex = isolated_home / "codex"
    codex.write_text("#!/usr/bin/env node\n")
    codex.chmod(0o700)
    monkeypatch.setenv("PATH", str(isolated_home))
    assert main(["open-tab", str(isolated_home), "--agent", "codex"]) == 0
    (record,) = runs.all_records()
    monkeypatch.setenv("PATH", "/missing")
    assert _launch(record).wait(timeout=10) == 0
    assert (isolated_home / "result").read_text().splitlines() == [
        str(codex),
        "--no-daemon",
        "-c",
        'tui.terminal_title=["spinner","thread-name"]',
        "resume",
        "00000000-0000-0000-0000-000000000001",
    ]


def test_codex_npm_requires_node_before_opening(
    isolated_home: Path,
    fake_backend: FakeBackend,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    codex = isolated_home / "codex"
    codex.write_text("#!/usr/bin/env node\n")
    codex.chmod(0o700)
    monkeypatch.setenv("PATH", str(isolated_home))
    assert main(["open-tab", "--agent", "codex"]) == 1
    assert "node" in capsys.readouterr().err
    assert not fake_backend.calls
    assert not runs.all_records()


def test_slow_batch_keeps_queued_names(isolated_home, fake_backend, monkeypatch):
    from cc_tty import delegate

    repo = _make_repo(isolated_home / "api")
    (isolated_home / "codex").touch(mode=0o700)
    monkeypatch.setenv("PATH", str(isolated_home))
    plan = isolated_home / "plan"
    plan.write_text(
        json.dumps([{"run": "serve"}, {"dir": str(repo), "agent": "codex"}])
    )
    observed = []

    def slow_open(commands, target):
        if not observed:
            queued = next(tab for tab in runs.all_records() if tab.kind == "codex")
            with monkeypatch.context() as m:
                now = queued.created_at + 91
                m.setattr(runs.time, "time", lambda: now)
                observed.append(delegate.session_name_for(repo, live=[]))

    monkeypatch.setattr(fake_backend, "open_tabs", slow_open)
    assert main(["open-tabs", str(plan)]) == 0
    assert observed == ["api2"]
    assert delegate.session_name_for(repo, live=[]) == "api2"
    now = runs.time.time() + 100
    monkeypatch.setattr(runs.time, "time", lambda: now)
    assert delegate.session_name_for(repo, live=[]) == "api"


def test_large_plan_reserves_before_opening_lock(
    isolated_home, fake_backend, monkeypatch
):
    from contextlib import contextmanager

    from cc_tty import delegate
    from cc_tty.commands import open_tabs

    repo = _make_repo(isolated_home / "api")
    (isolated_home / "codex").touch(mode=0o700)
    monkeypatch.setenv("PATH", str(isolated_home))
    plan = isolated_home / "large"
    plan.write_text(json.dumps([{"agent": "codex", "dir": str(repo)}] * 64))
    observed = []

    @contextmanager
    def before_open():
        with monkeypatch.context() as m:
            now = runs.time.time() + 100
            m.setattr(runs.time, "time", lambda: now)
            observed.append(delegate.session_name_for(repo, live=[]))
        yield

    monkeypatch.setattr(open_tabs, "opening_lock", before_open)
    assert main(["open-tabs", str(plan)]) == 0
    assert observed == ["api65"]


def test_large_plan_bounded_descriptors(isolated_home, fake_backend, monkeypatch):
    import resource

    (isolated_home / "codex").touch(mode=0o700)
    monkeypatch.setenv("PATH", str(isolated_home))
    plan = isolated_home / "large"
    plan.write_text(json.dumps([{"agent": "codex", "dir": str(isolated_home)}] * 64))
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    try:
        resource.setrlimit(resource.RLIMIT_NOFILE, (64, hard))
        assert main(["open-tabs", str(plan)]) == 0
    finally:
        resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))
    assert len([c for c in fake_backend.calls if c[0] == "open_tabs"]) == 64
