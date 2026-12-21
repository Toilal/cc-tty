from __future__ import annotations

import inspect
import subprocess
from pathlib import Path
from typing import Any, Callable

import pytest

from cc_tty import registry, runs, terminals
from cc_tty.cli import main
from cc_tty.sessions import Session
from cc_tty.terminals import Beside, Error, Unresponsive, Unsupported
from cc_tty.terminals.ghostty import macos

LISTING = "\n".join(
    [
        "11\t✳ api\t/src/api",
        "12\t◐ api2\t/src/api",
        "13\t~\t/home",
        "14\tvim\t/src/web",
    ]
)


def _session(name: str | None, cwd: str, in_supported_terminal: bool = True) -> Session:
    return Session(
        "s",
        1,
        cwd,
        name,
        None,
        None,
        cwd,
        None,
        in_supported_terminal=in_supported_terminal,
    )


def test_terminal_title_drops_claude_glyph() -> None:
    assert [t.title for t in macos.parse_terminals(LISTING)] == [
        "api",
        "api2",
        "~",
        "vim",
    ]


def test_a_terminal_whose_directory_is_not_known_yet_is_listed() -> None:
    terminals = macos.parse_terminals("11\t✳ api\n12\t~\t/home\n")

    assert [(t.id, t.title, t.working_directory) for t in terminals] == [
        ("11", "api", ""),
        ("12", "~", "/home"),
    ]
    assert macos.find_terminal(terminals, _session("api", "/src/api")).id == "11"  # type: ignore[union-attr]


def test_the_listing_gives_an_unknown_directory_as_empty() -> None:
    assert "if wd is missing value then set wd to" in macos.LIST_TERMINALS


def test_find_terminal_of_a_command_tab() -> None:
    terminals = [macos.Terminal("21", "▶ dev", ""), macos.Terminal("22", "✳ api", "")]

    found = macos.find_terminal(terminals, _session("▶ dev", "/src/web"))

    assert found is not None
    assert found.id == "21"


def test_find_terminal_by_name_then_unique_directory() -> None:
    terminals = macos.parse_terminals(LISTING)

    assert macos.find_terminal(terminals, _session("api2", "/src/api")).id == "12"  # type: ignore[union-attr]
    assert macos.find_terminal(terminals, _session(None, "/src/web")).id == "14"  # type: ignore[union-attr]
    assert macos.find_terminal(terminals, _session(None, "/src/api")) is None
    assert macos.find_terminal(terminals, _session("gone", "/nowhere")) is None


@pytest.fixture
def osascript_calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append({"argv": argv, "script": kwargs["input"]})
        stdout = LISTING if kwargs["input"] == macos.LIST_TERMINALS else "ok"
        return subprocess.CompletedProcess(argv, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(macos.subprocess, "run", fake_run)
    monkeypatch.setenv("SHELL", "/bin/zsh")
    return calls


def test_values_go_as_arguments_not_script_text(
    osascript_calls: list[dict[str, Any]],
) -> None:
    macos.MacOSBackend().open_tabs(['echo "hi"; claude'], "new-window")

    (call,) = osascript_calls
    assert call["argv"] == [
        "osascript",
        "-",
        "new-window",
        "/bin/zsh -lc 'echo \"hi\"; claude'",
    ]
    assert "echo" not in call["script"]


def test_split_passes_direction(
    osascript_calls: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(macos.procs, "find_claude_pid", lambda: None)
    monkeypatch.setattr(macos.sessions, "live", list)
    macos.MacOSBackend().split("claude", "down")

    assert osascript_calls[-1]["argv"][2:] == ["down", "/bin/zsh -lc claude", ""]


def test_split_targets_the_caller_terminal(
    osascript_calls: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(macos.procs, "find_claude_pid", lambda: 1)
    monkeypatch.setattr(macos.sessions, "live", lambda: [_session("api2", "/src/api")])
    macos.MacOSBackend().split("claude", "right")

    assert osascript_calls[-1]["argv"][2:] == ["right", "/bin/zsh -lc claude", "12"]
    assert "focus previous" in osascript_calls[-1]["script"]


def test_a_split_from_outside_any_session_splits_the_focused_terminal(
    osascript_calls: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(macos.procs, "find_claude_pid", lambda: None)
    monkeypatch.setattr(macos.sessions, "live", lambda: [_session("api", "/src/api")])

    macos.MacOSBackend().split("npm run dev", "right")

    (call,) = osascript_calls
    assert call["script"] == macos.SPLIT
    assert call["argv"][-1] == ""


def test_a_split_beside_a_name_no_terminal_has_fails_naming_it_and_opens_nothing(
    osascript_calls: list[dict[str, Any]],
) -> None:
    with pytest.raises(Error, match="beside 'api-server': no terminal has this title"):
        macos.MacOSBackend().split("tail -f log", "down", Beside(None, "api-server"))

    assert [c["script"] for c in osascript_calls] == [macos.LIST_TERMINALS]


def test_a_split_beside_a_name_two_terminals_have_fails_naming_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    listing = "21\t▶ dev\t/src/web\n22\t▶ dev\t/src/api\n"
    scripts: list[str] = []

    def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        scripts.append(kwargs["input"])
        return subprocess.CompletedProcess(argv, 0, stdout=listing, stderr="")

    monkeypatch.setattr(macos.subprocess, "run", fake_run)

    with pytest.raises(Error, match="beside 'dev': 2 terminals have this title"):
        macos.MacOSBackend().split("tail -f log", "down", Beside(None, "dev"))

    assert scripts == [macos.LIST_TERMINALS]


def test_a_split_from_a_session_whose_terminal_cannot_be_told_opens_nothing(
    osascript_calls: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(macos.procs, "find_claude_pid", lambda: 1)
    monkeypatch.setattr(macos.sessions, "live", lambda: [_session(None, "/src/api")])

    with pytest.raises(Error, match="which terminal runs the session '/src/api'"):
        macos.MacOSBackend().split("npm run dev", "right")

    assert [c["script"] for c in osascript_calls] == [macos.LIST_TERMINALS]


def test_a_split_from_a_session_outside_ghostty_splits_the_focused_terminal(
    osascript_calls: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    elsewhere = _session(None, "/src/api", in_supported_terminal=False)
    monkeypatch.setattr(macos.procs, "find_claude_pid", lambda: 1)
    monkeypatch.setattr(macos.sessions, "live", lambda: [elsewhere])

    macos.MacOSBackend().split("npm run dev", "right")

    assert [c["script"] for c in osascript_calls] == [macos.LIST_TERMINALS, macos.SPLIT]
    assert osascript_calls[-1]["argv"][-1] == ""


def test_a_split_whose_terminal_went_since_it_was_listed_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        stdout = LISTING if kwargs["input"] == macos.LIST_TERMINALS else "gone"
        return subprocess.CompletedProcess(argv, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(macos.subprocess, "run", fake_run)

    with pytest.raises(Error, match="beside 'api2': no terminal has this title"):
        macos.MacOSBackend().split("tail -f log", "down", Beside(None, "api2"))


def test_the_split_script_splits_the_terminal_asked_for_or_none() -> None:
    assert 'if (item 3 of argv) is "" then' in macos.SPLIT
    assert 'if current is missing value then return "gone"' in macos.SPLIT


def test_focus_finds_then_focuses_by_id(osascript_calls: list[dict[str, Any]]) -> None:
    assert macos.MacOSBackend().focus(_session("api", "/src/api"))

    assert osascript_calls[-1]["argv"][2:] == ["focus", "11"]


@pytest.mark.parametrize(("count", "expected"), [("1", 1), ("3", 3), ("", None)])
def test_caller_window_tabs_counts_the_tabs_of_the_callers_window(
    monkeypatch: pytest.MonkeyPatch, count: str, expected: int | None
) -> None:
    monkeypatch.setattr(macos.procs, "find_claude_pid", lambda: 1)
    monkeypatch.setattr(macos.sessions, "live", lambda: [_session("api2", "/src/api")])
    calls: list[list[str]] = []

    def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        stdout = LISTING if kwargs["input"] == macos.LIST_TERMINALS else count
        return subprocess.CompletedProcess(argv, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(macos.subprocess, "run", fake_run)

    assert macos.MacOSBackend().caller_window_tabs() == expected
    assert calls[-1][2:] == ["12"]


def test_caller_window_tabs_without_a_caller_session(
    osascript_calls: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(macos.procs, "find_claude_pid", lambda: None)
    monkeypatch.setattr(macos.sessions, "live", list)

    assert macos.MacOSBackend().caller_window_tabs() is None
    assert osascript_calls == []


SCRIPTS = {
    name: value
    for name, value in vars(macos).items()
    if name.isupper() and isinstance(value, str) and value.startswith("on run argv")
}


@pytest.mark.parametrize("name", sorted(set(SCRIPTS) - {"OPEN_TABS"}))
def test_a_script_starts_nothing_when_ghostty_is_not_running(name: str) -> None:
    statements = [line.strip() for line in SCRIPTS[name].splitlines() if line.strip()]

    assert statements[:2] == ["on run argv", macos.NOT_RUNNING_GUARD]


def test_opening_tabs_launches_ghostty() -> None:
    assert len(SCRIPTS) == 11
    assert macos.NOT_RUNNING_GUARD not in SCRIPTS["OPEN_TABS"]


def test_the_guard_is_written_once() -> None:
    assert inspect.getsource(macos).count("is not running then") == 1


@pytest.fixture
def ghostty_not_running(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """`osascript` as the guard makes it answer when Ghostty is not running."""
    scripts: list[str] = []

    def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        scripts.append(kwargs["input"])
        return subprocess.CompletedProcess(argv, 0, stdout="\n", stderr="")

    monkeypatch.setattr(macos.subprocess, "run", fake_run)
    monkeypatch.setattr(macos.procs, "find_claude_pid", lambda: 1)
    monkeypatch.setattr(macos.sessions, "live", lambda: [_session("api", "/src/api")])
    return scripts


def test_nothing_is_found_when_ghostty_is_not_running(
    ghostty_not_running: list[str],
) -> None:
    backend = macos.MacOSBackend()
    session = _session("api", "/src/api")

    assert backend.layout() == []
    assert backend.terminals() == []
    assert backend.focus(session) is False
    assert backend.close(session, lambda: pytest.fail("nothing to close")) is False
    assert backend.focused_title() is None
    assert backend.caller_window_tabs() is None
    assert backend.focus_caller() is False
    with pytest.raises(Unsupported, match="not running"):
        backend.split("claude", "right")


@pytest.mark.parametrize(
    "error",
    [
        subprocess.CalledProcessError(1, ["osascript"], stderr="(-1743)"),
        subprocess.TimeoutExpired(["osascript"], macos.TIMEOUT_SECONDS),
        FileNotFoundError(2, "osascript"),
    ],
)
def test_focus_and_layout_keep_their_word_when_osascript_fails(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    def fail(argv: list[str], **kwargs: Any) -> None:
        raise error

    monkeypatch.setattr(macos.subprocess, "run", fail)
    backend = macos.MacOSBackend()

    assert backend.focus(_session("api", "/src/api")) is False
    assert backend.layout() == []
    assert backend.focused_title() is None


REFUSED = (
    "35:41: execution error: Not authorized to send Apple events to Ghostty. (-1743)"
)
FAILURES = [
    (subprocess.CalledProcessError(1, ["osascript"], stderr=REFUSED), Error),
    (subprocess.TimeoutExpired(["osascript"], macos.TIMEOUT_SECONDS), Unresponsive),
    (FileNotFoundError(2, "No such file or directory"), Error),
]
CALLS: dict[str, Callable[[macos.MacOSBackend], object]] = {
    "open_tabs": lambda b: b.open_tabs(["claude"], "new-window"),
    "split": lambda b: b.split("claude", "right"),
    "split beside": lambda b: b.split("claude", "right", Beside(None, "api")),
    "equalize_splits": lambda b: b.equalize_splits(Beside(None, "api")),
    "focus_caller": lambda b: b.focus_caller(),
    "caller_window_tabs": lambda b: b.caller_window_tabs(),
    "close": lambda b: b.close(
        _session("api", "/src/api"), lambda: pytest.fail("nothing was closed")
    ),
    "terminals": lambda b: b.terminals(),
}


@pytest.fixture
def failing_osascript(monkeypatch: pytest.MonkeyPatch) -> list[Exception]:
    """`osascript` raising the error put in the list."""
    raised: list[Exception] = []

    def fail(argv: list[str], **kwargs: Any) -> None:
        raise raised[0]

    monkeypatch.setattr(macos.subprocess, "run", fail)
    monkeypatch.setattr(macos.procs, "find_claude_pid", lambda: 1)
    monkeypatch.setattr(macos.sessions, "live", lambda: [_session("api", "/src/api")])
    return raised


@pytest.mark.parametrize("call", sorted(CALLS))
@pytest.mark.parametrize(("failure", "expected"), FAILURES)
def test_a_failing_osascript_is_the_backends_error(
    failing_osascript: list[Exception],
    call: str,
    failure: Exception,
    expected: type[Error],
) -> None:
    failing_osascript.append(failure)

    with pytest.raises(expected) as caught:
        CALLS[call](macos.MacOSBackend())

    assert "\n" not in str(caught.value)


def test_a_refused_automation_permission_is_named(
    failing_osascript: list[Exception],
) -> None:
    failing_osascript.append(FAILURES[0][0])

    with pytest.raises(Error, match="grant the Automation permission"):
        macos.MacOSBackend().terminals()


def test_a_failing_script_is_told_by_the_last_line_of_its_error(
    failing_osascript: list[Exception],
) -> None:
    stderr = (
        "warning: a first line\n"
        "62:80: execution error: Ghostty got an error: No window 1. (-1728)\n"
    )
    failing_osascript.append(
        subprocess.CalledProcessError(1, ["osascript"], stderr=stderr)
    )

    with pytest.raises(Error) as caught:
        macos.MacOSBackend().terminals()

    assert str(caught.value) == (
        "Ghostty's AppleScript failed: Ghostty got an error: No window 1. (-1728)"
    )


def test_a_script_that_times_out_tells_the_wait_and_the_prompt(
    failing_osascript: list[Exception],
) -> None:
    failing_osascript.append(FAILURES[1][0])

    with pytest.raises(Unresponsive, match=r"within 30 s .*Automation prompt"):
        macos.MacOSBackend().terminals()


@pytest.mark.parametrize("command", ["open-tab", "split"])
@pytest.mark.parametrize(("failure", "expected"), FAILURES)
def test_a_command_ends_in_one_line_and_closes_its_record_when_osascript_fails(
    failing_osascript: list[Exception],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    command: str,
    failure: Exception,
    expected: type[Error],
) -> None:
    failing_osascript.append(failure)
    monkeypatch.setattr(macos.procs, "find_claude_pid", lambda: None)
    monkeypatch.setattr(macos.MacOSBackend, "missing", lambda self: None)
    monkeypatch.setattr(terminals, "backend", macos.MacOSBackend)
    repo = tmp_path / "api"
    (repo / ".git").mkdir(parents=True)
    where = ["right", str(repo)] if command == "split" else [str(repo)]

    assert main([command, *where]) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("cc-tty: ")
    assert captured.err.count("\n") == 1
    assert "Traceback" not in captured.err
    (record,) = runs.all_records()
    assert record.end_reason == registry.CLOSED


@pytest.mark.parametrize("title", [" source ", "source", ""])
def test_focus_source_title(monkeypatch, title):
    def run(argv, **kwargs):
        assert kwargs["input"] == macos.FOCUSED_TITLE
        return subprocess.CompletedProcess(argv, 0, stdout=title + "\n")

    monkeypatch.setattr(macos.subprocess, "run", run)
    assert macos.MacOSBackend().focused_title() == (title or None)


def test_focus_codex_caller_by_device(monkeypatch):
    monkeypatch.setenv("CODEX_THREAD_ID", "current")
    client = Session(
        "codex_current", 2, "/src", None, None, None, None, None, agent="codex"
    )
    monkeypatch.setattr(macos.sessions, "live", lambda: [client])
    monkeypatch.setattr(macos.procs, "tty_of", lambda pid: "/dev/ttys001")
    monkeypatch.setattr(macos.codex_tabs, "still_runs", lambda pid, key: True)
    calls = []

    def script(body, *args):
        calls.append((body, args))
        return "12\t/dev/ttys001" if body == macos.LIST_TERMINAL_TTYS else "ok"

    monkeypatch.setattr(macos, "osascript", script)
    assert macos.MacOSBackend().focus_caller()
    assert calls[-1] == (macos.ON_TERMINAL, ("focus", "12"))


def test_a_codex_caller_ghostty_cannot_tell_has_no_terminal(monkeypatch):
    monkeypatch.setenv("CODEX_THREAD_ID", "current")
    client = Session(
        "codex_current", 2, "/src", None, None, None, None, None, agent="codex"
    )
    monkeypatch.setattr(macos.sessions, "live", lambda: [client])
    monkeypatch.setattr(macos.procs, "tty_of", lambda pid: "/dev/ttys001")

    def script(body, *args):
        if body == macos.VERSION:
            return "1.3.1"
        raise macos.Error("no tty property")

    monkeypatch.setattr(macos, "osascript", script)
    backend = macos.MacOSBackend()
    assert backend.focus_caller() is False
    assert backend.caller_window_tabs() is None

    def silent(body, *args):
        raise macos.Unresponsive("Ghostty does not answer")

    monkeypatch.setattr(macos, "osascript", silent)
    with pytest.raises(macos.Unresponsive):
        backend.focus_caller()
