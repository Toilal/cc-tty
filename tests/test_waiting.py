from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from cc_tty import attention, idle, layout, procs, selfcmd, sessions, state, terminals
from cc_tty import cli as cli_module
from cc_tty.cli import main
from cc_tty.commands.waiting import duration_seconds
from cc_tty.terminals.ghostty import linux
from cc_tty.waiting import files, moves, roster, watcher
from tests.conftest import FakePs
from tests.modes import open_to_others, umask

T0 = 1_000_000.0
# `isolated_home` stubs them: their own tests need the real ones.
real_ensure_watching = watcher.ensure_watching
real_environ_var = procs.environ_var


def _session(name: str, in_supported_terminal: bool = True) -> sessions.Session:
    return sessions.Session(
        session_id=f"id-{name}",
        pid=1,
        cwd="/repo",
        name=name,
        account=None,
        config_dir=None,
        repo=None,
        terminal_id="1a" if in_supported_terminal else None,
        in_supported_terminal=in_supported_terminal,
    )


class Desktop:
    """Ghostty and the user as the watcher sees them: the focused terminal's title
    and the seconds since the last input."""

    def __init__(self, focused: str | None) -> None:
        self.focused = focused
        self.idle: float | None = 0.0
        self.focused_sessions: list[str] = []
        self.tabs: list[list[str]] = []

    def focused_title(self) -> str | None:
        return f"✳ {self.focused}" if self.focused else None

    def focus(self, session: sessions.Session) -> bool:
        self.focused_sessions.append(str(session.name))
        self.focused = session.name
        return True

    def layout(self) -> list[list[str]]:
        return [[f"✳ {name}" for name in window] for window in self.tabs]


@pytest.fixture(autouse=True)
def waiting_first() -> None:
    """Most tests here are about the queue: the band in waiting order."""
    roster.set_order("waiting")


@pytest.fixture(autouse=True)
def as_on_linux(monkeypatch: pytest.MonkeyPatch, fake_clock: Any) -> None:
    """The watcher's pace where no read costs a process, whatever the platform the
    tests run on, and reads that take no time unless a test sleeps."""
    monkeypatch.setattr(watcher, "SAMPLES_PER_TICK", 4)
    monkeypatch.setattr(watcher, "TITLE_REFRESH_SECONDS", 0.0)
    monkeypatch.setattr(fake_clock, "monotonic", lambda: fake_clock.slept)


@pytest.fixture
def live(monkeypatch: pytest.MonkeyPatch) -> list[sessions.Session]:
    found = [_session("api"), _session("web"), _session("docs")]
    monkeypatch.setattr(sessions, "live", lambda: found)
    return found


@pytest.fixture
def desktop(monkeypatch: pytest.MonkeyPatch, live: list[sessions.Session]) -> Desktop:
    found = Desktop(focused="api")
    monkeypatch.setattr(idle, "seconds", lambda: found.idle)
    return found


DELAY = 8.0
# Idle for long enough to be taken on after an answer, not for a switch.
AT_REST = 5.0


def _record(name: str, state: str, at: float, **options: object) -> None:
    options.setdefault("delay", DELAY)
    options.setdefault("auto_switch", attention.SETTING_ALL)
    attention.record(f"id-{name}", state, **options)  # type: ignore[arg-type]
    found = attention.recorded(f"id-{name}")
    assert found is not None
    found.at = at
    attention._save(f"id-{name}", found)


def _watcher(desktop: Desktop) -> watcher.Watcher:
    return watcher.Watcher(desktop)  # type: ignore[arg-type]


def _run(
    watching: watcher.Watcher, desktop: Desktop, ticks: list[tuple[float, float]]
) -> None:
    """Ticks at T0 + offset, the user idle for the given seconds."""
    for offset, idle_for in ticks:
        desktop.idle = idle_for
        watching.tick(T0 + offset)


def test_the_queue_takes_questions_first_then_the_longest_waiting(
    live: list[sessions.Session],
) -> None:
    live.append(_session("ops"))
    live.append(_session("elsewhere", in_supported_terminal=False))
    _record("api", attention.DONE, at=1)
    _record("web", attention.DONE, at=2)
    _record("docs", attention.WAITING, at=3)
    _record("ops", attention.WORKING, at=0)
    _record("elsewhere", attention.WAITING, at=0)

    found = roster.queue(live, attention.all_recorded(), leaving_out="id-web")

    assert [e.name for e in found] == ["docs", "api"]


def test_the_watcher_switches_only_where_auto_switch_lets_it(
    desktop: Desktop,
) -> None:
    _record("api", attention.WORKING, at=0)
    _record("web", attention.DONE, at=1, auto_switch="questions")
    watching = _watcher(desktop)

    _run(watching, desktop, [(0, 5), (3, 8)])

    assert files.read_pending() is None
    listed = json.loads(roster.roster_path().read_text())
    assert [(e["name"], e["queued"]) for e in listed] == [
        ("web", True),
        ("docs", False),
        ("api", False),
    ]


def test_a_visited_session_leaves_the_queue(live: list[sessions.Session]) -> None:
    _record("web", attention.DONE, at=1)
    attention.mark_served("id-web")

    assert roster.queue(live, attention.all_recorded()) == []


def test_idle_announces_then_switches_to_the_next_session(desktop: Desktop) -> None:
    _record("api", attention.WORKING, at=0)
    _record("web", attention.WAITING, at=1)
    watching = _watcher(desktop)

    _run(watching, desktop, [(0, 5), (1, 6)])
    assert files.read_pending() is None

    _run(watching, desktop, [(3, 8)])
    pending = files.read_pending()
    assert pending is not None
    assert (pending.from_session, pending.to_name, pending.kind) == (
        "id-api",
        "web",
        "waiting",
    )
    assert pending.deadline == T0 + 3 + watcher.COUNTDOWN_SECONDS

    _run(watching, desktop, [(4, 9), (7, 12)])
    assert desktop.focused_sessions == []

    _run(watching, desktop, [(8, 13)])
    assert desktop.focused_sessions == ["web"]
    assert files.read_pending() is None
    assert attention.recorded("id-web").served  # type: ignore[union-attr]
    assert watching.home == "id-api"


def test_input_calls_the_switch_off(desktop: Desktop) -> None:
    _record("api", attention.DONE, at=0)
    _record("web", attention.DONE, at=1)
    watching = _watcher(desktop)

    _run(watching, desktop, [(0, 8)])
    assert files.read_pending() is not None
    _run(watching, desktop, [(1, 0.4), (3, 2), (4, 3)])

    assert files.read_pending() is None
    assert desktop.focused_sessions == []


def test_a_nudged_mouse_does_not_end_the_idle_spell(desktop: Desktop) -> None:
    _record("api", attention.DONE, at=0)
    _record("web", attention.DONE, at=1)
    watching = _watcher(desktop)

    _run(watching, desktop, [(0, 5), (1, 0.2), (2, 1.2), (3, 2.2)])

    pending = files.read_pending()
    assert pending is not None
    assert pending.announced_at == T0 + 3


def test_a_single_key_ends_the_idle_spell(desktop: Desktop) -> None:
    _record("api", attention.DONE, at=0)
    _record("web", attention.DONE, at=1)
    watching = _watcher(desktop)
    _run(watching, desktop, [(0, 5)])

    keyboard = files.state_dir() / "keyboard"
    keyboard.parent.mkdir(parents=True, exist_ok=True)
    keyboard.write_text(str(T0 + 0.8))
    _run(watching, desktop, [(1, 0.2), (3, 2.2)])

    assert files.read_pending() is None
    _run(watching, desktop, [(8.8, 8)])
    assert files.read_pending() is not None


def test_input_seen_twice_within_a_second_ends_the_idle_spell(
    desktop: Desktop,
) -> None:
    _record("api", attention.DONE, at=0)
    _record("web", attention.DONE, at=1)
    watching = _watcher(desktop)

    _run(watching, desktop, [(0, 5), (1, 0.2), (1.25, 0.05), (3, 1.8)])

    assert files.read_pending() is None
    _run(watching, desktop, [(9.25, 8)])
    assert files.read_pending() is not None


def test_a_lone_input_during_the_countdown_stays(desktop: Desktop) -> None:
    _record("api", attention.DONE, at=0)
    _record("web", attention.DONE, at=1)
    watching = _watcher(desktop)
    _run(watching, desktop, [(0, 8)])
    assert files.read_pending() is not None

    _run(watching, desktop, [(2, 0.3), (5, 3.3), (20, 18.3)])

    assert files.read_pending() is None
    assert desktop.focused_sessions == []


def test_a_waiting_file_holding_a_key_of_a_later_version_is_read() -> None:
    directory = files.state_dir()
    state.make_dir(directory)
    trail = {"sessions": ["a", "b"], "names": ["api", "web"], "index": 1}
    trail.update({"moved_at": T0, "auto": True, "added": "later"})
    (directory / "trail.json").write_text(json.dumps(trail))
    pending = {"from_session": "a", "to_session": "b", "to_name": "web"}
    pending.update({"kind": "done", "announced_at": T0, "deadline": T0 + 3})
    (directory / "pending.json").write_text(json.dumps({**pending, "added": 1}))
    answering = {"target": "b", "origin": "a", "at": T0, "added": ["later"]}
    (directory / "answering.json").write_text(json.dumps(answering))

    assert files.read_trail() == files.Trail(["a", "b"], ["api", "web"], 1, T0, True)
    assert files.read_pending() == files.Pending("a", "b", "web", "done", T0, T0 + 3)
    assert files.read_answering() == files.Answering("b", "a", T0)
    assert not state.rejected_log().exists()


def test_a_waiting_file_that_holds_no_object_reads_as_absent() -> None:
    directory = files.state_dir()
    state.make_dir(directory)
    for name in ("trail.json", "pending.json", "answering.json"):
        (directory / name).write_text('["a", "list"]')

    assert files.read_trail() is None
    assert files.read_pending() is None
    assert files.read_answering() is None
    assert len(state.rejected_log().read_text().splitlines()) == 3


def test_stay_calls_the_switch_off_for_this_idle_period(desktop: Desktop) -> None:
    _record("api", attention.DONE, at=0)
    _record("web", attention.DONE, at=1)
    watching = _watcher(desktop)
    _run(watching, desktop, [(0, 8)])

    assert main(["waiting", "cancel"]) == 0
    _run(watching, desktop, [(1, 9), (5, 13), (30, 38)])

    assert files.read_pending() is None
    assert desktop.focused_sessions == []


def test_one_switch_per_idle_period(desktop: Desktop) -> None:
    _record("api", attention.DONE, at=0)
    _record("web", attention.DONE, at=1)
    _record("docs", attention.DONE, at=2)
    watching = _watcher(desktop)

    _run(watching, desktop, [(0, 8), (5, 13), (6, 14), (10, 18), (30, 38)])
    assert desktop.focused_sessions == ["web"]

    _run(watching, desktop, [(31, 0.5), (31.25, 0.05), (40, 8.8), (45, 13.8)])
    assert desktop.focused_sessions == ["web", "docs"]


def test_back_where_the_round_started_once_the_queue_is_empty(
    desktop: Desktop,
) -> None:
    _record("api", attention.DONE, at=0)
    _record("web", attention.DONE, at=1)
    watching = _watcher(desktop)
    _run(watching, desktop, [(0, 8), (5, 13)])
    assert desktop.focused_sessions == ["web"]

    _run(watching, desktop, [(10, 0.5), (10.25, 0.05), (19, 8.8)])
    pending = files.read_pending()
    assert pending is not None
    assert (pending.to_name, pending.kind) == ("api", files.HOME)
    _run(watching, desktop, [(24, 13.8)])

    assert desktop.focused_sessions == ["web", "api"]
    assert watching.home is None


@pytest.mark.parametrize(
    ("focused", "here", "options"),
    [
        ("api", attention.WAITING, {}),
        ("api", attention.DONE, {"auto_switch": "off"}),
        (None, attention.DONE, {}),
        ("a shell", attention.DONE, {}),
    ],
    ids=[
        "the session waits itself",
        "auto_switch off here",
        "ghostty not focused",
        "not a claude session",
    ],
)
def test_never_switches_away(
    desktop: Desktop, focused: str | None, here: str, options: dict[str, object]
) -> None:
    desktop.focused = focused
    _record("api", here, at=0, **options)
    _record("web", attention.WAITING, at=1)
    watching = _watcher(desktop)

    _run(watching, desktop, [(0, 8), (3, 11), (10, 18)])

    assert files.read_pending() is None
    assert desktop.focused_sessions == []


def test_the_delay_is_the_session_option(desktop: Desktop) -> None:
    _record("api", attention.DONE, at=0, delay=20.0)
    _record("web", attention.DONE, at=1)
    watching = _watcher(desktop)

    _run(watching, desktop, [(0, 8), (5, 13)])
    assert files.read_pending() is None
    _run(watching, desktop, [(12, 20)])
    assert files.read_pending() is not None


def _start_with(session: str, *options: str) -> None:
    assert main(["waiting", "start", "--session", f"id-{session}", *options]) == 0


def test_options_given_at_a_load_leave_the_state_its_date_and_the_visit_alone(
    live: list[sessions.Session],
) -> None:
    _record("web", attention.DONE, at=T0 - 60)
    attention.mark_served("id-web")

    _start_with("web", "--auto-switch", "questions", "--delay", "9")

    assert attention.recorded("id-web") == attention.Attention(
        attention.DONE,
        at=T0 - 60,
        auto_switch=attention.SETTING_QUESTIONS,
        delay=9.0,
        served=True,
    )


def test_options_given_for_a_session_that_recorded_no_state_record_none(
    live: list[sessions.Session],
) -> None:
    _start_with("web", "--auto-switch", "all", "--delay", "9")

    assert attention.recorded("id-web") is None


def test_an_option_left_out_at_a_load_keeps_the_one_recorded(
    live: list[sessions.Session],
) -> None:
    _record("web", attention.DONE, at=T0 - 60, delay=20.0)

    _start_with("web", "--auto-switch", "off")
    assert main(["waiting", "start", "--order", "tabs"]) == 0

    found = attention.recorded("id-web")
    assert found is not None
    assert (found.auto_switch, found.delay) == (attention.SETTING_OFF, 20.0)


def test_after_a_load_with_auto_switch_off_a_session_still_done_is_not_switched_to(
    desktop: Desktop,
) -> None:
    _record("api", attention.DONE, at=0)
    _record("web", attention.DONE, at=1)
    watching = _watcher(desktop)

    _start_with("web", "--auto-switch", "off", "--delay", "8")
    _run(watching, desktop, [(0, 8), (5, 13), (10, 18)])

    assert files.read_pending() is None
    assert desktop.focused_sessions == []


def test_after_a_load_with_auto_switch_off_the_session_is_not_switched_from(
    desktop: Desktop,
) -> None:
    _record("api", attention.DONE, at=0)
    _record("web", attention.DONE, at=1)
    watching = _watcher(desktop)

    _start_with("api", "--auto-switch", "off", "--delay", "8")
    _run(watching, desktop, [(0, 8), (5, 13)])

    assert files.read_pending() is None


def test_after_a_load_with_a_new_delay_the_next_switch_waits_for_it(
    desktop: Desktop,
) -> None:
    _record("api", attention.DONE, at=0)
    _record("web", attention.DONE, at=1)
    watching = _watcher(desktop)

    _start_with("api", "--auto-switch", "all", "--delay", "20")
    _run(watching, desktop, [(0, 8), (5, 13)])
    assert files.read_pending() is None

    _run(watching, desktop, [(12, 20)])
    assert files.read_pending() is not None


def test_paused_it_announces_nothing(desktop: Desktop) -> None:
    _record("api", attention.DONE, at=0)
    _record("web", attention.DONE, at=1)
    assert main(["waiting", "pause", "30m"]) == 0
    watching = _watcher(desktop)

    _run(watching, desktop, [(0, 8), (3, 11)])
    assert files.read_pending() is None

    assert main(["waiting", "resume"]) == 0
    _run(watching, desktop, [(4, 12)])
    assert files.read_pending() is not None


def test_the_focused_session_counts_as_visited(desktop: Desktop) -> None:
    _record("api", attention.DONE, at=0)

    _watcher(desktop).tick(T0)

    assert attention.recorded("id-api").served  # type: ignore[union-attr]


def test_a_state_recorded_during_a_look_is_not_marked_visited(
    desktop: Desktop, monkeypatch: pytest.MonkeyPatch
) -> None:
    _record("api", attention.DONE, at=0)
    looked_at = desktop.focused_title

    def title_then_a_question() -> str | None:
        _record("api", attention.WAITING, at=5)
        return looked_at()

    monkeypatch.setattr(desktop, "focused_title", title_then_a_question)

    _watcher(desktop).tick(T0)

    found = attention.recorded("id-api")
    assert found is not None
    assert (found.state, found.served) == (attention.WAITING, False)


def test_it_stops_once_no_session_runs_in_ghostty(
    desktop: Desktop, live: list[sessions.Session]
) -> None:
    live.clear()
    watching = _watcher(desktop)

    results = [watching.tick(T0 + i) for i in range(watcher.EMPTY_TICKS_BEFORE_EXIT)]

    assert results == [True] * (watcher.EMPTY_TICKS_BEFORE_EXIT - 1) + [False]


def test_it_keeps_listing_the_sessions_while_nothing_waits(desktop: Desktop) -> None:
    watching = _watcher(desktop)

    results = [watching.tick(T0 + i) for i in range(watcher.EMPTY_TICKS_BEFORE_EXIT)]

    assert all(results)


def test_it_never_switches_where_idle_time_cannot_be_told(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:
    _record("api", attention.DONE, at=0)
    _record("web", attention.WAITING, at=1)
    monkeypatch.setattr(idle, "seconds", lambda: None)
    watching = _watcher(desktop)

    assert watching.tick(T0)
    assert watching.tick(T0 + 20)

    assert files.read_pending() is None
    assert roster.roster_path().exists()


def test_what_the_watcher_writes_is_for_its_owner_only_whatever_the_umask(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:
    root = state.state_dir()
    shutil.rmtree(root)
    real_tick = watcher.Watcher.tick
    idle_for = iter([5.0, 13.0, 20.0])

    def tick(self: watcher.Watcher, now: float) -> bool:
        desktop.idle = next(idle_for, None)
        return desktop.idle is not None and real_tick(self, now)

    monkeypatch.setattr(watcher.Watcher, "tick", tick)
    monkeypatch.setattr(watcher.Watcher, "sample", lambda self, now: True)
    desktop.tabs = [["api", "web"], ["docs"]]

    with umask(0o002):
        roster.set_order("tabs")
        _record("api", attention.WORKING, at=0)
        _record("web", attention.DONE, at=1)
        files.take_over()
        files.resume()
        files.take_over()
        watcher.watch(desktop)  # type: ignore[arg-type]

    assert open_to_others(root) == {}
    written = {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()}
    assert {
        "waiting/events.log",
        "waiting/watch.lock",
        "waiting/by-hand",
        "waiting/tabs.json",
        "attention/id-web.json",
    } <= written
    assert any(name.startswith("layouts/") for name in written)


def test_one_watcher_at_a_time(desktop: Desktop) -> None:
    with watcher._watch_lock() as mine:
        assert mine
        assert watcher.is_watching()
        watcher.watch(desktop)  # type: ignore[arg-type]
    assert not watcher.is_watching()


def test_status_lists_the_queue(
    capsys: pytest.CaptureFixture[str], live: list[sessions.Session]
) -> None:
    _record("web", attention.WAITING, at=T0)

    assert main(["waiting"]) == 0

    out = capsys.readouterr().out
    assert "Not watching" in out
    assert "web: waits for your answer" in out


@pytest.mark.parametrize(
    ("text", "seconds"),
    [("30", 1800), ("90s", 90), ("30m", 1800), ("2h", 7200), ("1d", 86400)],
)
def test_pause_durations(text: str, seconds: int) -> None:
    assert duration_seconds(text) == seconds


def test_a_bad_pause_duration_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["waiting", "pause", "soon"]) == 2
    assert files.paused_until() is None


def test_linux_focused_title_is_the_active_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    windows = [
        {"title": "✳ web", "active": False, "tabs": []},
        {"title": "◑ api", "active": True, "tabs": []},
    ]
    monkeypatch.setattr(linux, "accessible_windows", lambda **_: windows)

    assert linux.LinuxBackend().focused_title() == "◑ api"

    windows[1]["active"] = False
    assert linux.LinuxBackend().focused_title() is None


def test_the_band_reads_where_the_watcher_writes(
    capsys: pytest.CaptureFixture[str], isolated_home: Path
) -> None:
    assert main(["waiting", "where"]) == 0

    assert capsys.readouterr().out.strip() == str(files.state_dir())


def test_each_switch_extends_the_trail(desktop: Desktop) -> None:
    _record("api", attention.DONE, at=0)
    _record("web", attention.DONE, at=1)
    _record("docs", attention.DONE, at=2)
    watching = _watcher(desktop)

    _run(watching, desktop, [(0, 8), (5, 13), (6, 0.5), (6.25, 0.05), (15, 8.8)])
    _run(watching, desktop, [(20, 13.8)])

    trail = files.read_trail()
    assert trail is not None
    assert trail.names == ["api", "web", "docs"]
    assert (trail.index, trail.auto) == (2, True)


def test_a_session_walked_to_leaves_the_queue_even_left_untouched(
    desktop: Desktop,
) -> None:
    _record("api", attention.WAITING, at=0)
    _record("web", attention.WAITING, at=1)
    _record("docs", attention.DONE, at=2)
    attention.mark_served("id-api")

    assert moves.walk(desktop, 1) == "web"  # type: ignore[arg-type]

    assert desktop.focused_sessions == ["web"]
    assert attention.recorded("id-api").served  # type: ignore[union-attr]
    assert attention.recorded("id-web").served  # type: ignore[union-attr]
    trail = files.read_trail()
    assert trail is not None
    assert (trail.names, trail.auto) == (["api", "web"], False)
    assert moves.walk(desktop, -1) == "api"  # type: ignore[arg-type]
    assert moves.walk(desktop, -1) == "docs"  # type: ignore[arg-type]


def test_the_command_walks_the_list(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    desktop: Desktop,
) -> None:

    monkeypatch.setattr(terminals, "backend", lambda: desktop)
    _record("api", attention.WAITING, at=0)
    _record("web", attention.DONE, at=1)
    desktop.focused = "web"

    assert main(["waiting", "back"]) == 0
    assert main(["waiting", "back"]) == 0

    assert capsys.readouterr().out.split() == [
        "Now",
        "on",
        "api.",
        "Now",
        "on",
        "docs.",
    ]


def test_a_switch_left_alone_is_undone(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:
    rung: list[int] = []
    monkeypatch.setattr(attention, "ring", lambda pid: rung.append(pid) or True)
    _record("api", attention.WORKING, at=0)
    _record("web", attention.WAITING, at=1)
    watching = _watcher(desktop)
    _run(watching, desktop, [(0, 8), (5, 13)])
    assert desktop.focused_sessions == ["web"]

    _run(watching, desktop, [(20, 28), (29, 37)])
    assert files.read_pending() is None
    _run(watching, desktop, [(30, 38)])
    pending = files.read_pending()
    assert pending is not None
    assert (pending.kind, pending.to_name) == (files.RETURN, "api")
    assert pending.deadline == T0 + 5 + watcher.RETURN_SECONDS

    _run(watching, desktop, [(35, 43)])

    assert desktop.focused_sessions == ["web", "api"]
    assert not attention.recorded("id-web").served  # type: ignore[union-attr]
    assert rung == [1]
    trail = files.read_trail()
    assert trail is not None
    assert (trail.index, trail.auto) == (0, False)


def test_doing_something_after_a_switch_keeps_it(desktop: Desktop) -> None:
    _record("api", attention.WORKING, at=0)
    _record("web", attention.WAITING, at=1)
    watching = _watcher(desktop)
    _run(watching, desktop, [(0, 8), (5, 13)])

    _run(watching, desktop, [(10, 0.5), (40, 30.5), (60, 50.5)])

    assert desktop.focused_sessions == ["web"]


def test_the_log_tells_why_a_switch_was_called_off(
    capsys: pytest.CaptureFixture[str], desktop: Desktop
) -> None:
    _record("api", attention.DONE, at=0)
    _record("web", attention.DONE, at=1)
    watching = _watcher(desktop)
    _run(watching, desktop, [(0, 8)])

    assert main(["waiting", "cancel", "Stay pressed"]) == 0
    _run(watching, desktop, [(1, 9)])
    assert main(["waiting", "log"]) == 0

    out = capsys.readouterr().out
    assert "announce done switch to web" in out
    assert "call off the switch to web: Stay pressed" in out


def _unmatched_title_events() -> list[str]:
    return [e for e in files.events(50) if "has matched no session" in e]


def test_a_focused_title_matching_no_session_for_a_minute_is_logged_once(
    desktop: Desktop,
) -> None:
    desktop.focused = "Claude Code"
    watching = _watcher(desktop)

    _run(watching, desktop, [(second, 0) for second in range(59)])
    assert _unmatched_title_events() == []
    _run(watching, desktop, [(second, 0) for second in range(59, 200)])

    (event,) = _unmatched_title_events()
    assert "title '✳ Claude Code' has matched no session for 60 s" in event
    assert "`cc-tty doctor`" in event


def test_a_title_matching_a_session_now_and_then_is_no_mismatch(
    desktop: Desktop,
) -> None:
    watching = _watcher(desktop)

    for second in range(200):
        desktop.focused = "api" if second % 50 == 0 else "vim"
        watching.tick(T0 + second)
    desktop.focused = None
    _run(watching, desktop, [(second, 0) for second in range(200, 300)])

    assert _unmatched_title_events() == []


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ("stops waiting", "target no longer waits"),
        ("leaves", "target gone"),
        ("focus moves", "focus now on '✳ docs'"),
    ],
)
def test_a_countdown_ends_once_its_switch_makes_no_sense(
    capsys: pytest.CaptureFixture[str],
    desktop: Desktop,
    live: list[sessions.Session],
    change: str,
    why: str,
) -> None:
    _record("api", attention.DONE, at=0)
    _record("web", attention.DONE, at=1)
    watching = _watcher(desktop)
    _run(watching, desktop, [(0, 8)])
    assert files.read_pending() is not None

    if change == "stops waiting":
        _record("web", attention.WORKING, at=2)
    elif change == "leaves":
        live[:] = [s for s in live if s.name != "web"]
    else:
        desktop.focused = "docs"
    _run(watching, desktop, [(1, 9)])

    assert files.read_pending() is None
    assert desktop.focused_sessions == []
    assert main(["waiting", "log"]) == 0
    assert f"call off the switch to web: {why}" in capsys.readouterr().out


def test_the_log_masks_home_paths_and_terminal_titles(
    capsys: pytest.CaptureFixture[str], isolated_home: Path
) -> None:
    title = f"{isolated_home.name}@laptop: {isolated_home}/api"
    files.log_event(f"call off the switch to web: focused {title}")
    files.log_event(f"cannot read {isolated_home}/.config/ghostty/config")

    assert main(["waiting", "log"]) == 0
    masked = capsys.readouterr().out
    assert main(["waiting", "log", "--full"]) == 0
    full = capsys.readouterr().out

    assert str(isolated_home) not in masked
    assert "focused …@…: ~/api" in masked
    assert "cannot read ~/.config/ghostty/config" in masked
    assert title in full
    assert f"{isolated_home}/.config/ghostty/config" in full


def test_the_band_walks_from_the_session_it_shows_in(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:

    monkeypatch.setattr(terminals, "backend", lambda: desktop)
    _record("api", attention.DONE, at=0)
    _record("web", attention.DONE, at=1)
    files.write_trail(files.Trail(["id-api", "id-web"], ["api", "web"], 1, T0, True))

    assert main(["waiting", "forward", "id-api"]) == 0

    assert desktop.focused_sessions == ["web"]
    assert not attention.recorded("id-api").served  # type: ignore[union-attr]


def test_the_list_goes_questions_first_then_finished_turns_then_the_rest(
    live: list[sessions.Session],
) -> None:
    live.append(_session("ops"))
    live.append(_session("idle"))
    live.append(_session("elsewhere", in_supported_terminal=False))
    _record("api", attention.WORKING, at=0)
    _record("web", attention.DONE, at=2)
    _record("docs", attention.WAITING, at=3)
    _record("ops", attention.DONE, at=1)
    _record("elsewhere", attention.WAITING, at=0)

    listed = roster.roster(live, attention.all_recorded())

    assert [e.name for e in listed] == ["docs", "ops", "web", "idle", "api"]


def test_the_watcher_lists_every_session_in_ghostty_for_the_bands(
    desktop: Desktop,
) -> None:
    _record("api", attention.WORKING, at=0)
    _record("web", attention.DONE, at=1)
    _record("docs", attention.WAITING, at=2)
    watching = _watcher(desktop)

    _run(watching, desktop, [(0, 0.5)])

    listed = json.loads(roster.roster_path().read_text())
    assert [(e["name"], e["state"]) for e in listed] == [
        ("docs", "waiting"),
        ("web", "done"),
        ("api", "working"),
    ]


def test_forward_goes_to_the_next_session_of_the_list(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:

    monkeypatch.setattr(terminals, "backend", lambda: desktop)
    _record("api", attention.DONE, at=0)
    _record("web", attention.DONE, at=1)
    _record("docs", attention.DONE, at=2)

    assert main(["waiting", "forward", "id-web"]) == 0

    assert desktop.focused_sessions == ["docs"]


def test_a_session_gone_leaves_the_trail(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:

    monkeypatch.setattr(terminals, "backend", lambda: desktop)
    _record("web", attention.DONE, at=1)
    files.write_trail(
        files.Trail(
            ["id-api", "id-closed", "id-docs"], ["api", "rebulk", "docs"], 0, T0, True
        )
    )

    assert main(["waiting", "forward", "id-api"]) == 0

    assert desktop.focused_sessions == ["docs"]
    trail = files.read_trail()
    assert trail is not None
    assert (trail.names, trail.index) == (["api", "docs"], 1)


def test_the_watcher_drops_the_sessions_gone_from_the_trail(desktop: Desktop) -> None:
    _record("api", attention.WORKING, at=0)
    _record("web", attention.DONE, at=1)
    files.write_trail(
        files.Trail(["id-closed", "id-api"], ["rebulk", "api"], 1, T0, True)
    )

    _run(_watcher(desktop), desktop, [(0, 0.5)])

    assert files.read_trail() is None


def _walked_ago(seconds: float) -> None:
    """The last step of the walk by hand, moved back in time."""
    path = files.state_dir() / "by-hand"
    at = path.stat().st_mtime - seconds
    os.utime(path, (at, at))


def test_a_walk_pauses_the_switches_for_ten_minutes_and_no_longer(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:

    monkeypatch.setattr(terminals, "backend", lambda: desktop)
    _record("api", attention.DONE, at=0)
    _record("web", attention.DONE, at=1)
    _record("docs", attention.DONE, at=2)
    assert main(["waiting", "to", "id-api", "--from", "id-web", "--pause"]) == 0
    watching = _watcher(desktop)

    _walked_ago(files.BY_HAND_SECONDS - 5)
    _run(watching, desktop, [(0, 8), (5, 13)])
    assert files.read_pending() is None

    _walked_ago(10)
    _run(watching, desktop, [(6, 14)])
    assert files.read_pending() is not None


def test_each_step_of_a_walk_restarts_its_ten_minutes(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:

    monkeypatch.setattr(terminals, "backend", lambda: desktop)
    assert main(["waiting", "forward", "id-api", "--pause"]) == 0
    _walked_ago(files.BY_HAND_SECONDS - 5)

    assert main(["waiting", "forward", "id-web", "--pause"]) == 0
    _walked_ago(10)

    until = files.by_hand_until()
    assert until is not None
    assert until - files.time.time() == pytest.approx(files.BY_HAND_SECONDS - 10, abs=2)
    _walked_ago(files.BY_HAND_SECONDS)
    assert files.by_hand_until() is None


def test_status_tells_when_the_pause_of_a_walk_ends(
    monkeypatch: pytest.MonkeyPatch,
    desktop: Desktop,
    capsys: pytest.CaptureFixture[str],
) -> None:

    monkeypatch.setattr(terminals, "backend", lambda: desktop)
    assert main(["waiting", "back", "id-web", "--pause"]) == 0
    until = files.by_hand_until()
    assert until is not None
    capsys.readouterr()

    assert main(["waiting"]) == 0

    out = capsys.readouterr().out
    assert f"Paused until {datetime.fromtimestamp(until):%H:%M}: you walked" in out
    _walked_ago(files.BY_HAND_SECONDS)
    assert main(["waiting"]) == 0
    assert "Paused" not in capsys.readouterr().out


def test_resume_lifts_the_pause_of_a_walk_at_once(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:

    monkeypatch.setattr(terminals, "backend", lambda: desktop)
    _record("api", attention.DONE, at=0)
    _record("web", attention.DONE, at=1)
    _record("docs", attention.DONE, at=2)
    files.write_trail(files.Trail(["id-api", "id-web"], ["api", "web"], 1, T0, False))
    assert main(["waiting", "back", "id-web", "--pause"]) == 0
    desktop.focused = "api"
    watching = _watcher(desktop)

    _run(watching, desktop, [(0, 8), (5, 13)])
    assert files.read_pending() is None

    assert main(["waiting", "resume"]) == 0
    _run(watching, desktop, [(6, 0.5), (6.25, 0.05), (15, 8.8)])
    assert files.read_pending() is not None


def test_new_code_on_disk_restarts_the_watcher(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:
    stamps = iter([1.0, 1.0, 2.0])
    monkeypatch.setattr(watcher, "_code_stamp", lambda: next(stamps))
    monkeypatch.setattr(watcher.Watcher, "tick", lambda self, now: True)
    monkeypatch.setattr(watcher.Watcher, "sample", lambda self, now: True)
    started: list[list[str]] = []
    monkeypatch.setattr(watcher.os, "execv", lambda path, argv: started.append(argv))

    watcher.watch(desktop)  # type: ignore[arg-type]

    assert len(started) == 1
    assert "'watch'" in started[0][-1]
    assert "watcher restarted on new code" in files.events(1)[0]


def test_the_code_stamp_follows_every_module_of_the_package(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    package = tmp_path / "cc_tty"
    (package / "waiting").mkdir(parents=True)
    for name in ("cli.py", "waiting/__init__.py"):
        (package / name).write_text("")
        os.utime(package / name, (T0, T0))
    monkeypatch.setattr(selfcmd, "PACKAGE", package)
    before = watcher._code_stamp()

    os.utime(package / "cli.py", (T0 + 5, T0 + 5))

    assert before == T0
    assert watcher._code_stamp() == T0 + 5


def test_the_code_stamp_covers_the_installed_package() -> None:
    cli = Path(cli_module.__file__).stat().st_mtime

    assert Path(cli_module.__file__).resolve().parent == selfcmd.PACKAGE
    assert watcher._code_stamp() >= cli


def test_walking_without_pause_keeps_the_switches(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:

    monkeypatch.setattr(terminals, "backend", lambda: desktop)
    files.write_trail(files.Trail(["id-api", "id-web"], ["api", "web"], 1, T0, False))

    assert main(["waiting", "back", "id-web"]) == 0

    assert files.by_hand_until() is None


def test_the_round_is_over_once_nothing_waits(desktop: Desktop) -> None:
    _record("api", attention.WORKING, at=0)
    _record("web", attention.DONE, at=1)
    files.write_trail(files.Trail(["id-api", "id-web"], ["api", "web"], 1, T0, False))
    desktop.focused = "web"
    watching = _watcher(desktop)

    _run(watching, desktop, [(0, 0.5)])

    assert files.read_trail() is None


def test_the_round_goes_on_while_a_session_waits(desktop: Desktop) -> None:
    _record("api", attention.WORKING, at=0)
    _record("web", attention.DONE, at=1)
    _record("docs", attention.DONE, at=2)
    files.write_trail(files.Trail(["id-api", "id-web"], ["api", "web"], 1, T0, False))
    desktop.focused = "web"

    _run(_watcher(desktop), desktop, [(0, 0.5)])

    assert files.read_trail() is not None


def test_walking_reaches_the_sessions_at_work_too(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:

    monkeypatch.setattr(terminals, "backend", lambda: desktop)
    _record("api", attention.WAITING, at=0)
    _record("web", attention.WORKING, at=1)
    _record("docs", attention.DONE, at=2)

    assert main(["waiting", "forward", "id-docs"]) == 0

    assert desktop.focused_sessions == ["web"]


def test_to_brings_the_session_picked_to_the_front(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:

    monkeypatch.setattr(terminals, "backend", lambda: desktop)
    _record("api", attention.DONE, at=0)
    _record("docs", attention.WAITING, at=1)
    attention.mark_served("id-api")

    assert main(["waiting", "to", "id-docs", "--from", "id-api"]) == 0

    assert desktop.focused_sessions == ["docs"]
    assert attention.recorded("id-api").served  # type: ignore[union-attr]
    assert attention.recorded("id-docs").served  # type: ignore[union-attr]
    assert main(["waiting", "to", "id-docs"]) == 2


def test_reload_is_asked_of_every_session() -> None:
    assert main(["waiting", "reload"]) == 0

    assert float((files.state_dir() / "reload").read_text()) > 0


def _listed() -> list[str]:
    return [e["name"] for e in json.loads(roster.roster_path().read_text())]


def test_the_band_follows_the_tabs_window_by_window(desktop: Desktop) -> None:
    roster.set_order("tabs")
    desktop.tabs = [["docs"], ["web", "api"]]
    _record("api", attention.WAITING, at=0)

    watcher.Watcher(desktop).tick(T0)

    assert _listed() == ["docs", "web", "api"]


def test_the_panes_of_a_tab_follow_it_once_the_user_moved_between_them(
    desktop: Desktop, live: list[sessions.Session]
) -> None:
    roster.set_order("tabs")
    for session, started in zip(live, (1.0, 2.0, 3.0)):
        session.started_at = started
    watching = _watcher(desktop)
    desktop.tabs = [["web", "api"]]
    watching.tick(T0)
    assert _listed() == ["web", "api", "docs"]

    desktop.tabs = [["docs", "api"]]
    desktop.focused = "docs"
    watching.tick(T0 + watcher.LIVE_REFRESH_SECONDS)

    assert _listed() == ["web", "docs", "api"]


def test_the_band_lists_by_start_either_way(
    desktop: Desktop, live: list[sessions.Session]
) -> None:
    for session, started in zip(live, (2.0, 1.0, 3.0)):
        session.started_at = started

    roster.set_order("oldest")
    watcher.Watcher(desktop).tick(T0)
    assert _listed() == ["web", "api", "docs"]

    roster.set_order("newest")
    watcher.Watcher(desktop).tick(T0)
    assert _listed() == ["docs", "api", "web"]


def test_walking_follows_the_band_as_listed(desktop: Desktop) -> None:
    roster.set_order("newest")
    for session, started in zip(sessions.live(), (1.0, 2.0, 3.0)):
        session.started_at = started
    watcher.Watcher(desktop).tick(T0)

    assert moves.walk(desktop, -1, "id-api") == "web"
    assert moves.walk(desktop, 1, "id-api") == "docs"


def test_a_session_changing_state_shows_in_the_list_at_once(desktop: Desktop) -> None:
    watcher.Watcher(desktop).tick(T0)

    assert main(["signal", "done", "--session", "id-web", "--order", "tabs"]) == 0

    states = {
        e["name"]: e["state"] for e in json.loads(roster.roster_path().read_text())
    }
    assert states["web"] == "done"
    assert roster.order() == "tabs"


def test_a_question_answered_takes_the_user_back(desktop: Desktop) -> None:
    _record("web", attention.WAITING, at=0)
    watching = _watcher(desktop)
    desktop.idle = AT_REST
    assert moves.go(desktop, "id-web", "id-api", answer=True) == "web"
    watching.tick(T0)
    assert desktop.focused_sessions == ["web"]

    _record("web", attention.WORKING, at=1)
    watching.tick(T0 + 1)

    assert desktop.focused_sessions == ["web", "api"]
    assert files.read_answering() is None


def test_no_way_back_once_the_user_went_elsewhere(desktop: Desktop) -> None:
    _record("web", attention.WAITING, at=0)
    watching = _watcher(desktop)
    desktop.idle = AT_REST
    moves.go(desktop, "id-web", "id-api", answer=True)
    watching.tick(T0)
    desktop.focused = "docs"
    watching.tick(T0 + 1)

    _record("web", attention.WORKING, at=1)
    watching.tick(T0 + 2)

    assert desktop.focused_sessions == ["web"]


def test_walking_to_a_session_brings_nobody_back(desktop: Desktop) -> None:
    _record("web", attention.WAITING, at=0)
    watching = _watcher(desktop)
    desktop.idle = AT_REST
    moves.go(desktop, "id-web", "id-api")
    watching.tick(T0)

    _record("web", attention.WORKING, at=1)
    watching.tick(T0 + 1)

    assert desktop.focused_sessions == ["web"]


def test_a_question_dismissed_keeps_the_user_there(desktop: Desktop) -> None:
    _record("web", attention.WAITING, at=0)
    watching = _watcher(desktop)
    desktop.idle = AT_REST
    moves.go(desktop, "id-web", "id-api", answer=True)
    watching.tick(T0)

    _record("web", attention.DONE, at=1)
    watching.tick(T0 + 1)
    _record("web", attention.WORKING, at=2)
    watching.tick(T0 + 2)

    assert desktop.focused_sessions == ["web"]


def test_answered_questions_chain_the_oldest_first_then_back(desktop: Desktop) -> None:
    _record("docs", attention.WAITING, at=2)
    _record("web", attention.WAITING, at=1)
    watching = _watcher(desktop)
    desktop.idle = AT_REST
    moves.go(desktop, "id-web", "id-api", answer=True)
    watching.tick(T0)

    _record("web", attention.WORKING, at=3)
    watching.tick(T0 + 1)
    assert desktop.focused_sessions == ["web", "docs"]

    watching.tick(T0 + 2)
    _record("docs", attention.WORKING, at=4)
    watching.tick(T0 + 3)

    assert desktop.focused_sessions == ["web", "docs", "api"]


def test_a_question_dismissed_in_the_chain_ends_it_there(desktop: Desktop) -> None:
    _record("docs", attention.WAITING, at=2)
    _record("web", attention.WAITING, at=1)
    watching = _watcher(desktop)
    desktop.idle = AT_REST
    moves.go(desktop, "id-web", "id-api", answer=True)
    watching.tick(T0)
    _record("web", attention.WORKING, at=3)
    watching.tick(T0 + 1)
    watching.tick(T0 + 2)

    _record("docs", attention.DONE, at=4)
    watching.tick(T0 + 3)

    assert desktop.focused_sessions == ["web", "docs"]
    assert files.read_answering() is None


def test_going_back_by_hand_ends_the_chain(desktop: Desktop) -> None:
    _record("web", attention.WAITING, at=0)
    moves.go(desktop, "id-web", "id-api", answer=True)

    moves.go(desktop, "id-api", "id-web")

    assert files.read_answering() is None


def test_without_automatic_switches_the_desktop_is_not_asked_for_input(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:
    asked: list[float] = []
    monkeypatch.setattr(idle, "seconds", lambda: asked.append(1) or 0.0)
    _record("api", attention.WAITING, at=0, auto_switch=attention.SETTING_OFF)
    _record("web", attention.DONE, at=0, auto_switch=attention.SETTING_OFF)
    watching = _watcher(desktop)

    watching.tick(T0)

    assert asked == []
    assert not watching.needs_idle

    _record("docs", attention.DONE, at=0)
    watching.tick(T0 + 1)

    assert asked
    assert watching.needs_idle


def test_the_tabs_are_walked_again_only_when_they_may_have_changed(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop, live: list[sessions.Session]
) -> None:
    roster.set_order("tabs")
    desktop.tabs = [["api", "web", "docs"]]
    walks: list[float] = []
    walk = desktop.layout
    monkeypatch.setattr(desktop, "layout", lambda: walks.append(1) or walk())
    watching = _watcher(desktop)

    watching.tick(T0)
    watching.tick(T0 + 1)
    assert len(walks) == 1

    desktop.focused = "web"
    watching.tick(T0 + 2)
    assert len(walks) == 2

    live.append(_session("ops"))
    watching.tick(T0 + 2 + watcher.LIVE_REFRESH_SECONDS)
    assert len(walks) == 3

    watching.tick(
        T0 + 3 + watcher.LIVE_REFRESH_SECONDS + watcher.LAYOUT_REFRESH_SECONDS
    )
    assert len(walks) == 4


def test_the_watcher_snapshots_the_tabs_it_walks_whatever_the_order(
    desktop: Desktop, live: list[sessions.Session]
) -> None:
    roster.set_order("waiting")
    desktop.tabs = [["api", "web"], ["docs"]]
    by_name = {s.name: s.session_id for s in live}

    _watcher(desktop).tick(T0)

    saved = layout.snapshots()
    assert saved[0].windows == [
        [by_name["api"], by_name["web"]],
        [by_name["docs"]],
    ]


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch, fake_clock: Any) -> list[float]:
    slept: list[float] = []
    sleep = fake_clock.sleep

    def recorded(seconds: float) -> None:
        slept.append(seconds)
        sleep(seconds)

    monkeypatch.setattr(fake_clock, "sleep", recorded)
    return slept


def _ticks(
    monkeypatch: pytest.MonkeyPatch, *outcomes: bool | BaseException
) -> list[float]:
    """`Watcher.tick` playing `outcomes` in turn: a result, or an error raised."""
    played = iter(outcomes)
    calls: list[float] = []

    def tick(self: watcher.Watcher, now: float) -> bool:
        calls.append(now)
        outcome = next(played)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr(watcher.Watcher, "tick", tick)
    monkeypatch.setattr(watcher.Watcher, "sample", lambda self, now: True)
    return calls


def test_a_failing_tick_does_not_end_the_watcher(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:
    calls = _ticks(monkeypatch, RuntimeError("boom"), True, False)

    watcher.watch(desktop)  # type: ignore[arg-type]

    assert len(calls) == 3
    failed = [e for e in files.events(10) if "tick failed" in e]
    assert len(failed) == 1
    assert re.search(
        r"tick failed: RuntimeError: boom \(test_waiting\.py:\d+\)$", failed[0]
    )
    assert "RuntimeError: boom" in files.error_log_path().read_text()
    assert files.events(1)[0].endswith("watcher stopped")


def test_the_watcher_gives_up_after_ten_failures_in_a_row(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop, sleeps: list[float]
) -> None:
    calls = _ticks(monkeypatch, *[OSError("disk full")] * 10)
    roster.write_roster([])

    watcher.watch(desktop)  # type: ignore[arg-type]

    assert len(calls) == watcher.FAILURES_BEFORE_GIVING_UP
    assert sleeps == [1, 2, 4, 8, 16, 30, 30, 30, 30]
    logged = files.events(10)
    assert sum("tick failed: OSError: disk full" in e for e in logged) == 1
    assert [e.split(" ", 1)[1] for e in logged[-2:]] == [
        "watcher gave up",
        "watcher stopped",
    ]
    assert not roster.roster_path().exists()


def test_a_tick_that_succeeds_resets_the_failures(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop, sleeps: list[float]
) -> None:
    error = RuntimeError("flaky")
    _ticks(monkeypatch, error, error, True, error, False)

    watcher.watch(desktop)  # type: ignore[arg-type]

    backoffs = [s for s in sleeps if s != watcher.TICK_SECONDS / 4]
    assert backoffs == [1, 2, 1]
    assert sum("tick failed" in e for e in files.events(20)) == 2


def test_a_failing_tick_calls_the_announced_switch_off(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:
    def announce_then_fail(self: watcher.Watcher, now: float) -> bool:
        if self.pending is None:
            self._set_pending(
                files.Pending("id-api", "id-web", "web", attention.DONE, now, now)
            )
            raise RuntimeError("boom")
        return False

    monkeypatch.setattr(watcher.Watcher, "tick", announce_then_fail)

    watcher.watch(desktop)  # type: ignore[arg-type]

    assert any(
        e.endswith("call off the switch to web: tick failed") for e in files.events(10)
    )
    assert files.read_pending() is None


def test_keyboard_interrupt_still_ends_the_watcher(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:
    calls = _ticks(monkeypatch, KeyboardInterrupt(), True)

    with pytest.raises(KeyboardInterrupt):
        watcher.watch(desktop)  # type: ignore[arg-type]

    assert len(calls) == 1
    assert files.events(1)[0].endswith("watcher stopped")


def test_what_escapes_the_watcher_goes_to_its_error_log(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(backend: object, wait: float = 0.0) -> None:
        raise ValueError("unexpected reply")

    monkeypatch.setattr(watcher, "watch", broken)

    assert main(["watch"]) == 1
    assert "ValueError: unexpected reply" in files.error_log_path().read_text()


def test_idle_time_unknown_is_asked_again_a_minute_later(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:
    _record("web", attention.WAITING, at=1)
    asked: list[float] = []
    monkeypatch.setattr(idle, "seconds", lambda: asked.append(1) and None)
    watching = _watcher(desktop)

    for second in range(60):
        watching.tick(T0 + second)
    assert len(asked) == 1
    assert not watching.idle_known

    watching.tick(T0 + watcher.IDLE_RETRY_SECONDS)
    assert len(asked) == 2
    unknown = [e for e in files.events(20) if "idle time unknown:" in e]
    assert len(unknown) == 1

    monkeypatch.setattr(idle, "seconds", lambda: 0.0)
    watching.tick(T0 + 2 * watcher.IDLE_RETRY_SECONDS)
    assert watching.idle_known
    monkeypatch.setattr(idle, "seconds", lambda: None)
    watching.tick(T0 + 2 * watcher.IDLE_RETRY_SECONDS + 1)
    unknown = [e for e in files.events(20) if "idle time unknown:" in e]
    assert len(unknown) == 2


def test_the_watcher_ticks_once_a_second_while_idle_time_is_unknown(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop, sleeps: list[float]
) -> None:
    _record("web", attention.WAITING, at=1)
    asked: list[float] = []
    monkeypatch.setattr(idle, "seconds", lambda: asked.append(1) and None)
    monkeypatch.setattr(watcher, "_code_stamp", lambda: 1.0)
    real_tick = watcher.Watcher.tick
    turns = iter(range(20))

    def tick(self: watcher.Watcher, now: float) -> bool:
        return next(turns) < 19 and real_tick(self, now)

    monkeypatch.setattr(watcher.Watcher, "tick", tick)

    watcher.watch(desktop)  # type: ignore[arg-type]

    assert sleeps == [watcher.TICK_SECONDS] * 19
    assert len(asked) == 1


def test_a_watcher_starting_removes_the_switch_a_killed_one_left(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:
    files.write_pending(
        files.Pending("id-api", "id-web", "web", attention.DONE, T0, T0 + 5)
    )
    found: list[files.Pending | None] = []

    def tick(self: watcher.Watcher, now: float) -> bool:
        found.append(files.read_pending())
        return False

    monkeypatch.setattr(watcher.Watcher, "tick", tick)

    watcher.watch(desktop)  # type: ignore[arg-type]

    assert found == [None]


def test_the_log_stays_bounded_while_one_watcher_logs() -> None:
    for event in range(1000):
        files.log_event(f"event {event}")

    logged = files.events(5000)
    assert len(logged) <= 2 * files.EVENTS_KEPT
    assert logged[-1].endswith("event 999")


def test_one_input_seen_by_a_tick_whose_reads_took_a_while_is_a_lone_input(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop, fake_clock: Any
) -> None:
    _record("api", attention.DONE, at=0)
    _record("web", attention.DONE, at=1)
    watching = _watcher(desktop)
    _run(watching, desktop, [(0, 5)])
    read = attention.all_recorded

    def read_slowly() -> dict[str, attention.Attention]:
        fake_clock.sleep(0.2)
        return read()

    # One input at T0 + 0.9, seen by the tick 0.2 s after it started, then by the
    # next sample.
    monkeypatch.setattr(attention, "all_recorded", read_slowly)
    _run(watching, desktop, [(1, 0.3)])
    monkeypatch.setattr(attention, "all_recorded", read)
    desktop.idle = 0.55
    assert watching.sample(T0 + 1.45)

    _run(watching, desktop, [(3, 2.1)])

    pending = files.read_pending()
    assert pending is not None
    assert pending.announced_at == T0 + 3


def test_next_goes_through_the_queue_one_session_a_call(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    desktop: Desktop,
    live: list[sessions.Session],
) -> None:

    monkeypatch.setattr(terminals, "backend", lambda: desktop)
    _record("api", attention.DONE, at=1)
    _record("web", attention.DONE, at=2)
    _record("docs", attention.DONE, at=3)

    for _ in range(4):
        assert main(["next"]) == 0

    assert desktop.focused_sessions == ["api", "web", "docs"]
    assert capsys.readouterr().out.splitlines()[-1] == "No session is waiting for you."


def test_next_leaves_out_a_session_visited_and_unchanged_since(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop, live: list[sessions.Session]
) -> None:

    monkeypatch.setattr(terminals, "backend", lambda: desktop)
    _record("api", attention.DONE, at=1)
    _record("web", attention.DONE, at=2)
    attention.mark_served("id-api")

    assert main(["next"]) == 0
    assert desktop.focused_sessions == ["web"]

    _record("api", attention.WAITING, at=3)
    assert main(["next"]) == 0
    assert desktop.focused_sessions == ["web", "api"]


def test_next_takes_a_question_before_an_older_finished_turn(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop, live: list[sessions.Session]
) -> None:

    monkeypatch.setattr(terminals, "backend", lambda: desktop)
    _record("api", attention.DONE, at=1)
    _record("web", attention.WAITING, at=2)

    assert main(["next"]) == 0
    assert main(["next"]) == 0

    assert desktop.focused_sessions == ["web", "api"]


def test_next_leaves_out_the_session_it_is_run_from(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop, live: list[sessions.Session]
) -> None:

    monkeypatch.setattr(terminals, "backend", lambda: desktop)
    monkeypatch.setattr(procs, "find_claude_pid", lambda: 77)
    live[0].pid = 77
    _record("api", attention.DONE, at=1)
    _record("web", attention.DONE, at=2)

    assert main(["next"]) == 0

    assert desktop.focused_sessions == ["web"]


def test_the_move_after_an_answer_waits_for_the_keys_to_rest(desktop: Desktop) -> None:
    _record("web", attention.WAITING, at=0)
    watching = _watcher(desktop)
    desktop.idle = AT_REST
    moves.go(desktop, "id-web", "id-api", answer=True)
    watching.tick(T0)

    _record("web", attention.WORKING, at=1)
    _run(watching, desktop, [(1, 0.3)])
    assert desktop.focused_sessions == ["web"]
    assert files.read_answering() is not None

    _run(watching, desktop, [(2, 0.4)])
    assert desktop.focused_sessions == ["web"]

    _run(watching, desktop, [(3, 1.4)])
    assert desktop.focused_sessions == ["web", "api"]
    assert files.read_answering() is None


def test_focusing_another_tab_calls_the_move_after_an_answer_off(
    desktop: Desktop,
) -> None:
    _record("web", attention.WAITING, at=0)
    watching = _watcher(desktop)
    desktop.idle = AT_REST
    moves.go(desktop, "id-web", "id-api", answer=True)
    watching.tick(T0)
    _record("web", attention.WORKING, at=1)
    _run(watching, desktop, [(1, 0.3)])

    desktop.focused = "docs"
    _run(watching, desktop, [(2, 1.3), (3, 2.3), (4, 3.3)])

    assert desktop.focused_sessions == ["web"]
    assert files.read_answering() is None


def test_a_user_still_typing_long_after_answering_stays(desktop: Desktop) -> None:
    _record("web", attention.WAITING, at=0)
    watching = _watcher(desktop)
    desktop.idle = AT_REST
    moves.go(desktop, "id-web", "id-api", answer=True)
    watching.tick(T0)
    _record("web", attention.WORKING, at=1)

    stay = int(watcher.ANSWER_STAY_SECONDS)
    _run(watching, desktop, [(second, 0.2) for second in range(1, stay + 3)])
    _run(watching, desktop, [(stay + 3, 1.2), (stay + 4, 2.2)])

    assert desktop.focused_sessions == ["web"]
    assert files.read_answering() is None


def test_a_session_asking_again_keeps_the_user_until_that_answer(
    desktop: Desktop,
) -> None:
    _record("web", attention.WAITING, at=0)
    watching = _watcher(desktop)
    desktop.idle = AT_REST
    moves.go(desktop, "id-web", "id-api", answer=True)
    watching.tick(T0)
    _record("web", attention.WORKING, at=1)
    _run(watching, desktop, [(1, 0.3)])

    _record("web", attention.WAITING, at=2)
    _run(watching, desktop, [(2, 1.3), (3, 2.3)])
    assert desktop.focused_sessions == ["web"]

    _record("web", attention.WORKING, at=3)
    _run(watching, desktop, [(4, 3.3)])
    assert desktop.focused_sessions == ["web", "api"]


def test_where_input_cannot_be_told_the_move_after_an_answer_waits_a_second(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:
    monkeypatch.setattr(idle, "seconds", lambda: None)
    _record("web", attention.WAITING, at=0, auto_switch=attention.SETTING_OFF)
    watching = _watcher(desktop)
    moves.go(desktop, "id-web", "id-api", answer=True)
    watching.tick(T0)

    _record("web", attention.WORKING, at=1, auto_switch=attention.SETTING_OFF)
    watching.tick(T0 + 1)
    assert desktop.focused_sessions == ["web"]

    keyboard = files.state_dir() / "keyboard"
    keyboard.write_text(str(T0 + 1.5))
    watching.tick(T0 + 2)
    assert desktop.focused_sessions == ["web"]

    watching.tick(T0 + 3)
    assert desktop.focused_sessions == ["web", "api"]


def test_an_answer_under_way_has_the_desktop_asked_for_input(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:
    asked: list[float] = []
    monkeypatch.setattr(idle, "seconds", lambda: asked.append(1) or AT_REST)
    _record("web", attention.WAITING, at=0, auto_switch=attention.SETTING_OFF)
    watching = _watcher(desktop)

    watching.tick(T0)
    assert asked == []

    moves.go(desktop, "id-web", "id-api", answer=True)
    watching.tick(T0 + 1)
    assert len(asked) == 1


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """The real `ensure_watching`, the watchers it starts listed in place of
    started, on a machine where no watcher of 0.8.0 or before runs."""
    commands: list[list[str]] = []
    run = subprocess.Popen

    def popen(argv: list[str], **options: Any) -> Any:
        # `procs` asks `ps` off Linux.
        if argv[0] == "ps":
            return run(argv, **options)
        assert options["start_new_session"]
        commands.append(argv)
        return None

    monkeypatch.setattr(watcher, "ensure_watching", real_ensure_watching)
    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(procs, "commands_ending", lambda text: [])
    return commands


def _running(version: str, package: str = "/opt/earlier/cc_tty") -> None:
    """A watcher of `version` holds the lock: this process, for its pid to be one
    that runs."""
    files.write_running(files.Running(version, package, os.getpid(), None))


@pytest.mark.parametrize(
    ("earlier", "later"),
    [
        ("0.8.0", "0.8.1"),
        ("0.9.3", "0.10.0"),
        ("0.99.99", "1.0.0"),
        ("1.2.3", "1.2.10"),
        ("", "0.0.1"),
        ("unknown", "0.0.1"),
    ],
)
def test_versions_are_ordered_by_their_numbers(earlier: str, later: str) -> None:
    assert watcher.version_key(earlier) < watcher.version_key(later)
    assert watcher.gives_way(earlier, "/a", later, "/b")
    assert not watcher.gives_way(later, "/b", earlier, "/a")


def test_no_watcher_running_starts_one(started: list[list[str]]) -> None:
    watcher.ensure_watching()

    assert len(started) == 1
    assert "['watch', '--wait', '10']" in started[0][-1]
    assert files.read_step_down() is None


def test_a_watcher_of_this_version_is_left_alone(started: list[list[str]]) -> None:
    with watcher._watch_lock():
        _running(watcher.__version__, str(selfcmd.PACKAGE))

        watcher.ensure_watching()

    assert started == []
    assert files.read_step_down() is None


def test_a_watcher_of_a_later_version_keeps_running(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop, started: list[list[str]]
) -> None:
    monkeypatch.setattr(watcher, "__version__", "0.9.0")
    calls = _ticks(monkeypatch, True, True, False)
    monkeypatch.setattr(watcher, "_code_stamp", lambda: 1.0)
    real_turn = watcher._turn

    def turn(watching: watcher.Watcher) -> bool:
        # A session of an earlier version changes state.
        monkeypatch.setattr(watcher, "__version__", "0.8.1")
        watcher.ensure_watching()
        monkeypatch.setattr(watcher, "__version__", "0.9.0")
        return real_turn(watching)

    monkeypatch.setattr(watcher, "_turn", turn)

    watcher.watch(desktop)  # type: ignore[arg-type]

    assert len(calls) == 3
    assert started == []
    assert files.read_step_down() is None
    assert files.events(1)[0].endswith("watcher stopped")


def test_a_watcher_of_an_earlier_version_gives_way_to_the_one_started(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop, started: list[list[str]]
) -> None:
    monkeypatch.setattr(watcher, "__version__", "0.8.1")
    calls = _ticks(monkeypatch, True, True, True)
    monkeypatch.setattr(watcher, "_code_stamp", lambda: 1.0)
    real_turn = watcher._turn

    def turn(watching: watcher.Watcher) -> bool:
        going_on = real_turn(watching)
        if len(calls) == 2:
            # A session of a later version changes state, twice.
            monkeypatch.setattr(watcher, "__version__", "0.9.0")
            watcher.ensure_watching()
            watcher.ensure_watching()
            monkeypatch.setattr(watcher, "__version__", "0.8.1")
        return going_on

    monkeypatch.setattr(watcher, "_turn", turn)
    roster.write_roster([])

    watcher.watch(desktop)  # type: ignore[arg-type]

    assert len(calls) == 2
    assert len(started) == 1
    assert "['watch', '--wait', '10']" in started[0][-1]
    assert files.events(1)[0].endswith("watcher stepped down for version 0.9.0")
    assert files.read_running() is None
    assert roster.roster_path().exists()
    assert not watcher.is_watching()


def test_the_watcher_started_takes_over_once_the_lock_is_free(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop, fake_clock: Any
) -> None:
    monkeypatch.setattr(watcher, "__version__", "0.9.0")
    files.write_step_down(
        files.StepDown("0.9.0", str(selfcmd.PACKAGE), fake_clock.time())
    )
    running: list[files.Running | None] = []

    def tick(self: watcher.Watcher, now: float) -> bool:
        running.append(files.read_running())
        return False

    monkeypatch.setattr(watcher.Watcher, "tick", tick)

    watcher.watch(desktop, wait=watcher.HAND_OVER_SECONDS)  # type: ignore[arg-type]

    assert running == [
        files.Running(
            "0.9.0", str(selfcmd.PACKAGE), os.getpid(), procs.proc_start(os.getpid())
        )
    ]
    assert files.read_step_down() is None
    assert files.read_running() is None
    assert not any("refused" in event for event in files.events(10))


def test_two_watchers_started_at_once_leave_one(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop, sleeps: list[float]
) -> None:
    ticked: list[watcher.Watcher] = []

    def tick(self: watcher.Watcher, now: float) -> bool:
        ticked.append(self)
        # The other watcher, started as this one was, while this one has the lock.
        watcher.watch(desktop, wait=watcher.HAND_OVER_SECONDS)  # type: ignore[arg-type]
        return False

    monkeypatch.setattr(watcher.Watcher, "tick", tick)

    watcher.watch(desktop, wait=watcher.HAND_OVER_SECONDS)  # type: ignore[arg-type]

    assert len(ticked) == 1
    waited = sum(sleeps)
    assert 0 <= waited - watcher.HAND_OVER_SECONDS <= 2 * watcher.LOCK_POLL_SECONDS
    assert [e for e in files.events(10) if "started" in e] == [files.events(10)[0]]


def test_a_watcher_refuses_to_step_down_for_an_earlier_version(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop, fake_clock: Any
) -> None:
    monkeypatch.setattr(watcher, "__version__", "0.9.0")
    monkeypatch.setattr(watcher, "_code_stamp", lambda: 1.0)
    calls = _ticks(monkeypatch, True, False)
    files.write_step_down(
        files.StepDown("0.8.1", "/opt/earlier/cc_tty", fake_clock.time())
    )

    watcher.watch(desktop)  # type: ignore[arg-type]

    assert len(calls) == 2
    assert files.read_step_down() is None
    logged = files.events(10)
    assert sum("asked to step down for version 0.8.1: refused" in e for e in logged)
    assert logged[-1].endswith("watcher stopped")


def test_a_request_to_step_down_no_watcher_waits_behind_is_dropped(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop, fake_clock: Any
) -> None:
    monkeypatch.setattr(watcher, "__version__", "0.9.0")
    monkeypatch.setattr(watcher, "_code_stamp", lambda: 1.0)
    calls = _ticks(monkeypatch, True, False)
    asked_at = fake_clock.time() - watcher.HAND_OVER_SECONDS - 1
    files.write_step_down(files.StepDown("0.9.1", "/opt/later/cc_tty", asked_at))

    watcher.watch(desktop)  # type: ignore[arg-type]

    assert len(calls) == 2
    assert files.read_step_down() is None
    assert files.events(1)[0].endswith("watcher stopped")


def test_a_second_caller_leaves_the_taking_over_to_the_first(
    monkeypatch: pytest.MonkeyPatch, started: list[list[str]], fake_clock: Any
) -> None:
    monkeypatch.setattr(watcher, "__version__", "0.9.0")
    with watcher._watch_lock():
        _running("0.8.1")

        watcher.ensure_watching()
        watcher.ensure_watching()
        assert len(started) == 1

        fake_clock.sleep(watcher.HAND_OVER_SECONDS + 1)
        watcher.ensure_watching()

    assert len(started) == 2
    asked = files.read_step_down()
    assert asked is not None
    assert (asked.version, asked.package) == ("0.9.0", str(selfcmd.PACKAGE))


def test_a_later_caller_asks_over_an_earlier_request(
    monkeypatch: pytest.MonkeyPatch, started: list[list[str]], fake_clock: Any
) -> None:
    with watcher._watch_lock():
        _running("0.8.1")
        monkeypatch.setattr(watcher, "__version__", "0.9.0")
        watcher.ensure_watching()

        monkeypatch.setattr(watcher, "__version__", "0.9.1")
        watcher.ensure_watching()

    assert len(started) == 2
    asked = files.read_step_down()
    assert asked is not None
    assert asked.version == "0.9.1"


def test_a_watcher_of_this_version_whose_folder_is_gone_is_replaced(
    started: list[list[str]], tmp_path: Path
) -> None:
    kept = tmp_path / "kept" / "cc_tty"
    kept.mkdir(parents=True)
    with watcher._watch_lock():
        _running(watcher.__version__, str(kept))
        watcher.ensure_watching()
        assert started == []

        _running(watcher.__version__, str(tmp_path / "removed" / "cc_tty"))
        watcher.ensure_watching()

    assert len(started) == 1
    assert files.read_step_down() is not None


def test_a_watcher_whose_code_is_gone_stops(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:
    stamps = iter([1.0, 0.0])
    monkeypatch.setattr(watcher, "_code_stamp", lambda: next(stamps))
    _ticks(monkeypatch, *[True] * 10)

    watcher.watch(desktop)  # type: ignore[arg-type]

    assert files.events(1)[0].endswith("watcher stopped: its code is gone")
    assert not watcher.is_watching()


# What every watcher up to 0.8.0 runs as.
WATCHER_0_8_0 = (
    "python3 -c import sys; sys.path.insert(0, '/opt/earlier'); "
    "from cc_tty.cli import main; sys.exit(main(['watch']))"
)


def test_the_watchers_started_now_are_told_from_those_that_record_nothing() -> None:
    assert watcher._UNRECORDED_WATCHER in WATCHER_0_8_0
    assert not any(watcher._UNRECORDED_WATCHER in word for word in watcher._command())


def test_the_user_s_processes_are_found_by_their_command_line_on_linux(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(procs, "LINUX", True)
    monkeypatch.setattr(procs, "PROC", tmp_path)
    lines = {
        "41": WATCHER_0_8_0.replace(" ", "\0", 2),
        "42": "python3\0-c\0main(['watch', '--wait', '10'])",
        "44": f"grep\0-rn\0{watcher._UNRECORDED_WATCHER}\0src",
        str(os.getpid()): WATCHER_0_8_0,
        "self": WATCHER_0_8_0,
    }
    for name, line in lines.items():
        (tmp_path / name).mkdir()
        (tmp_path / name / "cmdline").write_text(line)
    (tmp_path / "43").mkdir()

    assert procs.commands_ending(watcher._UNRECORDED_WATCHER) == [41]


def test_the_user_s_processes_are_found_by_their_command_line_off_linux(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[tuple[str, ...]] = []
    table = "\n".join(
        [
            f"   41 {WATCHER_0_8_0}",
            "   42 python3 -c main(['watch', '--wait', '10'])",
            f"   44 grep -rn {watcher._UNRECORDED_WATCHER} src",
            f"{os.getpid():>5} {WATCHER_0_8_0}",
        ]
    )
    monkeypatch.setattr(procs, "LINUX", False)
    monkeypatch.setattr(procs, "_run_ps", lambda *args: asked.append(args) or table)

    assert procs.commands_ending(watcher._UNRECORDED_WATCHER) == [41]
    assert asked == [("-xww", "-o", "pid=,command=")]


def test_a_record_of_the_running_watcher_that_cannot_be_read_is_none() -> None:
    path = files.state_dir() / "watcher.json"
    path.parent.mkdir(parents=True, exist_ok=True)

    path.write_text('{"version": 1, "package": "/opt", "pid": "soon", "start": null}')
    assert files.read_running() is None

    path.write_text('{"version": "0.9.0"}')
    assert files.read_running() is None

    path.write_text('{"version": 1, "package": "/opt", "pid": "12", "start": null}')
    assert files.read_running() == files.Running("1", "/opt", 12, None)


def test_a_watcher_that_records_nothing_is_ended_for_the_one_started(
    monkeypatch: pytest.MonkeyPatch, started: list[list[str]]
) -> None:
    asked: list[str] = []
    monkeypatch.setattr(
        procs, "commands_ending", lambda text: asked.append(text) or [4242, 4243]
    )
    monkeypatch.setattr(
        procs,
        "environ_var",
        lambda pid, name: os.environ.get(name) if pid == 4242 else "/elsewhere",
    )
    signals: list[tuple[int, int]] = []
    monkeypatch.setattr(os, "kill", lambda pid, signum: signals.append((pid, signum)))
    with watcher._watch_lock():
        watcher.ensure_watching()

    assert asked == [watcher._UNRECORDED_WATCHER]
    assert signals == [(4242, signal.SIGTERM)]
    assert len(started) == 1


def test_a_lock_held_without_a_record_nor_such_a_watcher_starts_nothing(
    monkeypatch: pytest.MonkeyPatch, started: list[list[str]]
) -> None:
    monkeypatch.setattr(os, "kill", lambda pid, signum: pytest.fail("a signal sent"))
    with watcher._watch_lock():
        watcher.ensure_watching()

        files.write_running(files.Running("0.8.1", "/opt/earlier", 2**22 + 1, "gone"))
        watcher.ensure_watching()

    assert started == []
    assert files.read_step_down() is None


def test_asking_whether_a_watcher_runs_keeps_no_one_from_asking() -> None:
    with watcher._watch_lock(shared=True) as free:
        assert free
        assert not watcher.is_watching()

    with watcher._watch_lock() as mine:
        assert mine
        assert watcher.is_watching()


def _claude_sessions(fake_ps: FakePs, home: Path, count: int) -> None:
    directory = home / ".claude" / "sessions"
    directory.mkdir(parents=True)
    for index in range(count):
        pid = 2000 + index
        fake_ps.processes[pid] = (1, "04:00", "/usr/local/bin/claude")
        entry = {"pid": pid, "sessionId": f"s{index}", "cwd": "/work/api"}
        (directory / f"{pid}.json").write_text(json.dumps(entry))


def test_off_linux_a_session_s_environment_is_asked_once(
    monkeypatch: pytest.MonkeyPatch, fake_ps: FakePs, isolated_home: Path
) -> None:
    _claude_sessions(fake_ps, isolated_home, 5)
    asked: list[int] = []

    def ps_e(pid: int) -> str:
        asked.append(pid)
        return "claude HOME=/home/user TERM_PROGRAM=ghostty"

    monkeypatch.setattr(procs, "environ_var", real_environ_var)
    monkeypatch.setattr(procs, "_ps_e", ps_e)
    monkeypatch.setattr(procs, "_environments", {})
    monkeypatch.setattr(idle, "seconds", lambda: 0.0)
    watching = watcher.Watcher(Desktop(focused=None))  # type: ignore[arg-type]

    for tick in range(10):
        watching.tick(T0 + tick * watcher.LIVE_REFRESH_SECONDS)

    assert len(watching._live) == 5
    assert all(session.in_supported_terminal for session in watching._live)
    assert sorted(asked) == [2000, 2001, 2002, 2003, 2004]

    fake_ps.processes[2000] = (1, "00:01", "/usr/local/bin/claude")
    monkeypatch.setattr(FakePs, "LSTART", "Wed Dec  2 11:30:00 2026")
    procs.environ_var(2000, "TERM_PROGRAM")
    with procs.snapshot():
        procs.environ_var(2000, "TERM_PROGRAM")
        procs.environ_var(2000, "GHOSTTY_SURFACE_ID")
    assert asked.count(2000) == 3


class CountingDesktop(Desktop):
    def __init__(self, focused: str | None) -> None:
        super().__init__(focused)
        self.title_reads = 0

    def focused_title(self) -> str | None:
        self.title_reads += 1
        return super().focused_title()


def test_where_the_title_costs_a_process_it_is_read_at_every_tick_only_while_one_waits(
    monkeypatch: pytest.MonkeyPatch, live: list[sessions.Session]
) -> None:
    monkeypatch.setattr(watcher, "TITLE_REFRESH_SECONDS", 5.0)
    monkeypatch.setattr(idle, "seconds", lambda: pytest.fail("idle time asked"))
    desktop = CountingDesktop(focused="api")
    for name in ("api", "web", "docs"):
        _record(name, attention.WORKING, at=0, auto_switch=attention.SETTING_OFF)
    watching = _watcher(desktop)

    for second in range(10):
        watching.tick(T0 + second)
    assert desktop.title_reads == 2

    _record("web", attention.WAITING, at=1, auto_switch=attention.SETTING_OFF)
    for second in range(10, 15):
        watching.tick(T0 + second)
    assert desktop.title_reads == 2 + 5

    desktop.focused = "web"
    for second in range(15, 20):
        watching.tick(T0 + second)
    assert attention.recorded("id-web").served  # type: ignore[union-attr]
    assert desktop.title_reads == 2 + 5 + 1


def test_where_the_idle_time_costs_a_process_it_is_read_once_a_tick(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop, sleeps: list[float]
) -> None:
    monkeypatch.setattr(watcher, "SAMPLES_PER_TICK", 1)
    monkeypatch.setattr(watcher, "_code_stamp", lambda: 1.0)
    asked: list[float] = []
    monkeypatch.setattr(idle, "seconds", lambda: asked.append(1) or 0.0)
    _record("api", attention.WORKING, at=0)
    real_tick = watcher.Watcher.tick
    turns = iter(range(6))

    def tick(self: watcher.Watcher, now: float) -> bool:
        return next(turns) < 5 and real_tick(self, now)

    monkeypatch.setattr(watcher.Watcher, "tick", tick)

    watcher.watch(desktop)  # type: ignore[arg-type]

    assert len(asked) == 5
    assert sleeps == [watcher.TICK_SECONDS] * 5


def test_input_seen_by_two_ticks_in_a_row_ends_the_idle_spell_read_once_a_tick(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:
    monkeypatch.setattr(watcher, "SAMPLES_PER_TICK", 1)
    _record("api", attention.DONE, at=0)
    _record("web", attention.DONE, at=1)
    watching = _watcher(desktop)

    _run(watching, desktop, [(0, 5), (1, 0.6), (2, 0.2), (4, 2.2)])
    assert files.read_pending() is None

    _run(watching, desktop, [(9.8, 8)])
    assert files.read_pending() is not None


def test_a_lone_input_stays_one_where_the_idle_time_is_read_once_a_tick(
    monkeypatch: pytest.MonkeyPatch, desktop: Desktop
) -> None:
    monkeypatch.setattr(watcher, "SAMPLES_PER_TICK", 1)
    _record("api", attention.DONE, at=0)
    _record("web", attention.DONE, at=1)
    watching = _watcher(desktop)

    _run(watching, desktop, [(0, 5), (1, 0.6), (2, 1.6), (3, 2.6)])

    pending = files.read_pending()
    assert pending is not None
    assert pending.announced_at == T0 + 3


@pytest.mark.parametrize("setting", ["questions", "all", "off"])
def test_codex_approval_is_manual_only(
    desktop: Desktop, live: list[sessions.Session], setting: str
) -> None:
    live[1].agent = "codex"
    _record("api", attention.WORKING, at=0)
    _record("web", attention.WAITING, at=1, auto_switch=setting)
    watching = _watcher(desktop)
    _run(watching, desktop, [(0, 8), (6, 14)])
    assert files.read_pending() is None
    assert desktop.focused_sessions == []
    assert roster.queue(live, attention.all_recorded())[0].session == live[1]


def test_codex_approval_during_completion_countdown(
    desktop: Desktop, live: list[sessions.Session]
) -> None:
    live[1].agent = "codex"
    _record("api", attention.WORKING, at=0)
    _record("web", attention.DONE, at=1)
    watching = _watcher(desktop)
    _run(watching, desktop, [(0, 8)])
    assert files.read_pending() is not None
    _record("web", attention.WAITING, at=2)
    _run(watching, desktop, [(6, 14)])
    assert files.read_pending() is None
    assert desktop.focused_sessions == []


@pytest.mark.parametrize("home", ["claude", "codex"])
def test_the_round_does_not_go_home_to_a_codex_approval(
    desktop: Desktop, live: list[sessions.Session], home: Any
) -> None:
    live[0].agent = home
    _record("api", attention.WORKING, at=0)
    _record("web", attention.DONE, at=1)
    watching = _watcher(desktop)
    _run(watching, desktop, [(0, 8), (5, 13)])
    assert desktop.focused_sessions == ["web"]
    _record("api", attention.WAITING, at=6)

    _run(watching, desktop, [(10, 0.5), (10.25, 0.05), (19, 8.8)])

    assert (files.read_pending() is None) is (home == "codex")


def test_codex_approval_after_a_claude_answer(
    desktop: Desktop, live: list[sessions.Session]
) -> None:
    live[2].agent = "codex"
    _record("web", attention.WAITING, at=0)
    _record("docs", attention.WAITING, at=1)
    watching = _watcher(desktop)
    desktop.idle = AT_REST
    moves.go(desktop, "id-web", "id-api", answer=True)
    watching.tick(T0)
    _record("web", attention.WORKING, at=2)
    watching.tick(T0 + 1)
    assert desktop.focused_sessions == ["web", "api"]


@pytest.mark.parametrize("event", ["quiet", "desktop", "unknown", "key"])
def test_input_during_local_refresh(
    desktop: Desktop, monkeypatch: pytest.MonkeyPatch, event: str
) -> None:
    _record("api", attention.WORKING, at=0)
    _record("web", attention.WAITING, at=1)
    watching = _watcher(desktop)
    _run(watching, desktop, [(0, 8)])
    assert files.read_pending() is not None
    read = attention.all_recorded
    last_key = None

    def refresh() -> dict[str, attention.Attention]:
        nonlocal last_key
        if event == "desktop":
            desktop.idle = 0.1
        elif event == "unknown":
            desktop.idle = None
        elif event == "key":
            last_key = T0 + 4
        return read()

    monkeypatch.setattr(attention, "all_recorded", refresh)
    monkeypatch.setattr(files, "last_keystroke", lambda: last_key)
    _run(watching, desktop, [(5, 13)])
    assert desktop.focused_sessions == (["web"] if event == "quiet" else [])
    assert files.read_pending() is None


@pytest.mark.parametrize("event", ["quiet", "approval", "pause"])
def test_local_completion_during_input_sample(
    desktop: Desktop,
    live: list[sessions.Session],
    monkeypatch: pytest.MonkeyPatch,
    event: str,
) -> None:
    live[1].agent = "codex"
    _record("api", attention.WORKING, at=0)
    _record("web", attention.DONE, at=1)
    watching = _watcher(desktop)
    _run(watching, desktop, [(0, 8)])
    assert files.read_pending()

    def sample() -> float:
        if event == "approval":
            _record("web", attention.WAITING, at=2)
        elif event == "pause":
            files.pause(60)
        return 13

    monkeypatch.setattr(idle, "seconds", sample)
    _run(watching, desktop, [(5, 13)])
    assert desktop.focused_sessions == (["web"] if event == "quiet" else [])
