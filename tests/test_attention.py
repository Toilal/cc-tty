from __future__ import annotations

import argparse
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from cc_tty import attention, cli, locks, procs, state
from cc_tty.cli import build_parser, main
from cc_tty.waiting import roster


@pytest.fixture
def tty(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """The session's terminal, a plain file, and this process playing Claude."""
    device = tmp_path / "pts-7"
    device.write_bytes(b"")
    monkeypatch.setattr(procs, "find_claude_pid", lambda: 4242)
    monkeypatch.setattr(
        procs, "tty_of", lambda pid: str(device) if pid == 4242 else None
    )
    monkeypatch.setenv("GHOSTTY_SURFACE_ID", "1a2b")
    return device


@pytest.mark.parametrize(
    ("setting", "waiting", "done"),
    [("all", True, True), ("questions", True, False), ("off", False, False)],
)
def test_which_states_a_setting_covers(setting: str, waiting: bool, done: bool) -> None:
    assert attention.applies(attention.WAITING, setting) is waiting
    assert attention.applies(attention.DONE, setting) is done
    assert not attention.applies(attention.WORKING, setting)


def test_an_unset_or_unknown_auto_switch_reads_as_off() -> None:
    assert attention.auto_switch_setting("") == "off"
    assert attention.auto_switch_setting("bogus") == "off"
    assert attention.auto_switch_setting("questions") == "questions"
    assert attention.auto_switch_setting("all") == "all"


def test_a_signal_without_its_options_is_never_switched_to(tty: Path) -> None:
    assert main(["signal", "done", "--session", "s1"]) == 0

    found = attention.recorded("s1")
    assert found is not None
    assert found.auto_switch == attention.SETTING_OFF
    assert not attention.applies(found.state, found.auto_switch)


@pytest.mark.parametrize(
    "written",
    [
        {"state": "done", "at": 5.0},
        {"state": "waiting", "at": 5.0, "auto_switch": "always"},
        {"state": "waiting", "at": 5.0, "auto_switch": None},
    ],
)
def test_a_record_without_a_known_auto_switch_reads_as_off(
    written: dict[str, Any],
) -> None:
    path = attention._path("s1")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(written))

    found = attention.recorded("s1")

    assert found is not None
    assert found.auto_switch == attention.SETTING_OFF


USER_CONFIG = json.loads(
    (
        Path(__file__).parent.parent / "plugin" / ".claude-plugin" / "plugin.json"
    ).read_text()
)["userConfig"]


def _signal_option(name: str) -> argparse.Action:
    parser = build_parser()
    commands = next(
        a for a in parser._actions if isinstance(a, argparse._SubParsersAction)
    )
    return next(
        a for a in commands.choices["signal"]._actions if name in a.option_strings
    )


def test_the_orders_are_those_of_the_plugin_option() -> None:
    declared = USER_CONFIG["order"]

    assert list(roster.ORDERS) == declared["options"]
    assert list(cli.ORDERS) == declared["options"]
    assert list(_signal_option("--order").choices or []) == declared["options"]
    assert roster.order() == declared["default"]


def test_the_auto_switch_values_are_those_of_the_plugin_option() -> None:
    declared = USER_CONFIG["auto_switch"]

    assert sorted(attention.SETTINGS) == sorted(declared["options"])
    assert sorted(_signal_option("--auto-switch").choices or []) == sorted(
        declared["options"]
    )
    assert declared["default"] == attention.DEFAULT_AUTO_SWITCH
    assert attention.Attention("done").auto_switch == declared["default"]


def test_the_notify_values_are_those_of_the_plugin_option() -> None:
    declared = USER_CONFIG["notify"]

    assert sorted(attention.SETTINGS) == sorted(declared["options"])


def test_the_default_delay_is_the_plugin_option_s() -> None:
    declared = USER_CONFIG["auto_switch_delay"]["default"]

    assert declared == attention.DEFAULT_DELAY_SECONDS
    assert _signal_option("--delay").default == declared
    assert attention.Attention("done").delay == declared


def test_signal_records_the_state_and_rings_the_tab(tty: Path) -> None:
    argv = ["signal", "done", "--session", "s1", "--bell", "--auto-switch", "questions"]
    assert main([*argv, "--delay", "5"]) == 0

    assert tty.read_bytes() == b"\a"
    found = attention.recorded("s1")
    assert found is not None
    assert (found.state, found.auto_switch, found.delay) == ("done", "questions", 5.0)
    assert not found.served


@pytest.mark.parametrize(
    ("title", "rings"), [("api", False), ("web", True), (None, True)]
)
def test_unless_focused_rings_only_a_session_the_user_is_not_before(
    monkeypatch: pytest.MonkeyPatch, tty: Path, title: str | None, rings: bool
) -> None:
    from cc_tty import sessions, terminals

    api = sessions.Session("s1", 4242, "/repo", "api", None, None, "/repo", "0x1")
    web = sessions.Session("s2", 4343, "/web", "web", None, None, "/web", "0x2")
    monkeypatch.setattr(sessions, "live", lambda: [api, web])
    monkeypatch.setattr(
        terminals, "backend", lambda: SimpleNamespace(focused_title=lambda: title)
    )
    argv = ["signal", "waiting", "--session", "s1", "--bell", "--unless-focused"]

    assert main(argv) == 0

    assert tty.read_bytes() == (b"\a" if rings else b"")
    assert attention.recorded("s1").state == "waiting"  # type: ignore[union-attr]


def test_without_bell_nothing_rings(tty: Path) -> None:
    assert main(["signal", "working", "--session", "s1"]) == 0

    assert tty.read_bytes() == b""
    assert attention.recorded("s1") is not None


def test_outside_ghostty_nothing_rings(
    monkeypatch: pytest.MonkeyPatch, tty: Path
) -> None:
    monkeypatch.delenv("GHOSTTY_SURFACE_ID")
    monkeypatch.delenv("TERM_PROGRAM", raising=False)

    assert main(["signal", "waiting", "--session", "s1", "--bell"]) == 0

    assert tty.read_bytes() == b""
    assert attention.recorded("s1") is not None


@pytest.mark.parametrize(
    ("surface_id", "term_program", "inside"),
    [("0x1a", "vscode", False), (None, "ghostty", True), ("0x1a", None, True)],
)
def test_a_hook_is_in_ghostty_by_the_one_rule_and_doctor_says_the_same(
    monkeypatch: pytest.MonkeyPatch,
    surface_id: str | None,
    term_program: str | None,
    inside: bool,
) -> None:
    from cc_tty.commands import doctor

    for name, value in (
        ("GHOSTTY_SURFACE_ID", surface_id),
        ("TERM_PROGRAM", term_program),
    ):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)

    assert attention.in_supported_terminal() is inside
    assert doctor._inside_terminal().detail == ("yes" if inside else "no")


def test_any_state_of_a_session_in_ghostty_starts_the_watcher(
    monkeypatch: pytest.MonkeyPatch, tty: Path
) -> None:
    started: list[bool] = []
    monkeypatch.setattr(
        "cc_tty.waiting.watcher.ensure_watching", lambda: started.append(True)
    )

    main(["signal", "working", "--session", "s1"])
    main(["signal", "done", "--session", "s1", "--auto-switch", "off"])

    assert started == [True, True]


def test_a_new_state_is_not_served_yet() -> None:
    attention.record("s1", attention.DONE)
    attention.mark_served("s1")
    assert attention.recorded("s1").served  # type: ignore[union-attr]

    attention.record("s1", attention.WAITING)

    assert not attention.recorded("s1").served  # type: ignore[union-attr]


def test_marking_served_the_state_seen_leaves_a_newer_one() -> None:
    attention.record("s1", attention.DONE)
    seen = attention.recorded("s1")
    attention.record("s1", attention.WAITING)

    attention.mark_served("s1", seen)
    assert not attention.recorded("s1").served  # type: ignore[union-attr]

    attention.mark_served("s1", attention.recorded("s1"))
    assert attention.recorded("s1").served  # type: ignore[union-attr]


def test_marking_served_keeps_a_key_a_later_version_stored() -> None:
    attention.record("s1", attention.WAITING)
    path = attention._path("s1")
    stored = json.loads(path.read_text())
    path.write_text(json.dumps({**stored, "waiting_for": "a permission"}))

    attention.mark_served("s1")

    assert json.loads(path.read_text()) == {
        **stored,
        "served": True,
        "waiting_for": "a permission",
    }


def test_marking_served_racing_a_new_state_keeps_the_new_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(locks, "time", time)
    attention.record("s1", attention.DONE)
    read, go_on = threading.Event(), threading.Event()
    real_parse = attention._parse

    def parse(path: Path, data: Any) -> attention.Attention | None:
        found = real_parse(path, data)
        if threading.current_thread() is not threading.main_thread():
            read.set()
            go_on.wait(5)
        return found

    monkeypatch.setattr(attention, "_parse", parse)
    serving = threading.Thread(target=attention.mark_served, args=("s1",))
    serving.start()
    read.wait(5)
    recording = threading.Thread(
        target=attention.record, args=("s1", attention.WORKING)
    )
    recording.start()
    time.sleep(0.2)
    go_on.set()
    serving.join()
    recording.join()

    found = attention.recorded("s1")
    assert found is not None
    assert found.state == attention.WORKING
    assert not found.served


def test_the_end_of_a_session_forgets_its_state(
    monkeypatch: pytest.MonkeyPatch, tty: Path
) -> None:
    import io
    import json

    attention.record("s1", attention.DONE)
    monkeypatch.setattr(
        "sys.stdin",
        io.StringIO(json.dumps({"session_id": "s1", "reason": "prompt_input_exit"})),
    )

    assert main(["hook", "session-end"]) == 0

    assert attention.recorded("s1") is None


def test_the_bell_goes_to_the_session_terminal(tty: Path) -> None:
    assert attention.ring(4242)
    assert not attention.ring(1)
    assert tty.read_bytes() == b"\a"


BAD_IDS = ["../outside", "nested/inside", "..", ""]


def _state_file_at(session_id: str) -> Path:
    """A well-formed state where a path built from `session_id` would land."""
    path = state.state_dir() / "attention" / f"{session_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"state": "waiting", "at": 1.0}))
    return path


@pytest.mark.parametrize("session_id", BAD_IDS)
def test_a_session_id_that_is_no_file_name_has_no_state(session_id: str) -> None:
    _state_file_at(session_id)

    assert attention.recorded(session_id) is None


@pytest.mark.parametrize("session_id", BAD_IDS)
def test_a_session_id_that_is_no_file_name_changes_no_file(session_id: str) -> None:
    path = _state_file_at(session_id)
    before = path.read_text()

    with pytest.raises(state.InvalidId):
        attention.record(session_id, attention.DONE)
    attention.mark_served(session_id)
    attention.forget(session_id)

    assert path.read_text() == before


@pytest.mark.parametrize("session_id", BAD_IDS)
def test_signal_refuses_a_session_id_that_is_no_file_name(
    session_id: str, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _state_file_at(session_id)
    before = path.read_text()

    code = main(["signal", "done", "--session", session_id])

    assert code != 0
    assert "not a session id" in capsys.readouterr().err
    assert path.read_text() == before
    written = [p for p in state.state_dir().rglob("*") if p.is_file()]
    assert written == [path.resolve()]
