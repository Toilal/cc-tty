from __future__ import annotations

import io
import json
import subprocess
import time
from pathlib import Path

import pytest

from cc_tty import layout, registry, restore, runs, selfcmd
from cc_tty.cli import main
from cc_tty.sessions import Session
from cc_tty.terminals.ghostty import macos
from cc_tty.waiting import roster
from tests.conftest import real_snapshot_soon


def _session(session_id: str, name: str | None) -> Session:
    return Session(session_id, 1, "/repo", name, None, None, "/repo", None)


class LayoutBackend:
    name = "fake"

    def __init__(
        self, titles: list[list[str]], caller_window_tabs: int | None = None
    ) -> None:
        self.titles = titles
        self.tabs_beside_caller = caller_window_tabs
        self.opened: list[tuple[list[str], str]] = []
        self.focused_caller = False

    def available(self) -> bool:
        return True

    def layout(self) -> list[list[str]]:
        return self.titles

    def open_tabs(self, commands: list[str], target: str) -> None:
        self.opened.append((list(commands), target))

    def caller_window_tabs(self) -> int | None:
        return self.tabs_beside_caller

    def focus_caller(self) -> bool:
        self.focused_caller = True
        return True


def test_title_key_drops_claude_glyphs() -> None:
    assert layout.title_key("✳ api2") == "api2"
    assert layout.title_key("◐ api") == "api"
    assert layout.title_key("~/src") == "~/src"


GLYPH_NAMES = ["[api]", "#42-fix", "-x", "🚀 api", "api ", "api"]


@pytest.mark.parametrize("name", GLYPH_NAMES)
def test_a_name_starting_with_a_glyph_matches_its_tab_title(name: str) -> None:
    live = [_session("a", name), _session("b", "web")]

    assert layout.match([[f"✳ {name}", "◐ web"]], live) == [["a", "b"]]


@pytest.mark.parametrize("name", GLYPH_NAMES)
def test_the_focused_session_is_found_whatever_its_name_starts_with(name: str) -> None:
    live = [_session("a", name), _session("b", "web")]

    assert roster.focused_session(f"✳ {name}", live) == "a"
    assert roster.focused_session("◐ web", live) == "b"


@pytest.mark.parametrize("name", GLYPH_NAMES)
def test_macos_finds_the_terminal_whatever_the_name_starts_with(name: str) -> None:
    terminals = [
        macos.Terminal("11", f"✳ {name}", "/work/api"),
        macos.Terminal("12", "◐ web", "/work/api"),
    ]

    found = macos.find_terminal(terminals, _session("a", name))

    assert found is not None
    assert found.id == "11"


def test_a_title_of_glyphs_alone_is_no_session() -> None:
    live = [_session("a", "🚀"), _session("b", None)]

    assert roster.focused_session("✳ 🚀", live) is None
    assert layout.match([["✳ 🚀", "🔔"]], live) == []


def test_two_names_alike_but_for_their_glyphs_match_no_tab() -> None:
    live = [_session("a", "api"), _session("b", "[api")]

    assert roster.focused_session("✳ api", live) is None
    assert layout.match([["✳ api"]], live) == []


def test_match_by_name_and_drop_unknown_or_ambiguous() -> None:
    live = [_session("a", "api"), _session("b", "web"), _session("c", "web")]

    windows = layout.match([["✳ api", "~", "✳ web"], ["vim"]], live)

    assert windows == [["a"]]


def test_take_saves_only_changes(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> None:
    live = [_session("a", "api"), _session("b", "web")]
    monkeypatch.setattr(layout.sessions, "live", lambda: live)
    backend = LayoutBackend([["✳ web", "✳ api"]])

    first = layout.take(backend)  # type: ignore[arg-type]
    layout.take(backend)  # type: ignore[arg-type]

    assert first is not None
    assert first.windows == [["b", "a"]]
    assert len(layout.snapshots()) == 1


def _save(windows: list[list[str]], taken_at: float) -> None:
    directory = layout.snapshots_dir()
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{int(taken_at * 1e9)}.json").write_text(
        json.dumps({"taken_at": taken_at, "windows": windows})
    )


def test_arrange_follows_the_snapshot_holding_most_sessions(
    isolated_home: Path,
) -> None:
    now = time.time()
    _save([["b", "a"], ["x", "c"]], now - 60)
    _save([["z"]], now)

    groups = layout.arrange(["a", "b", "c", "new"], lambda s: s)

    assert groups == [["b", "a"], ["c", "new"]]


def test_arrange_without_snapshot_keeps_one_window(isolated_home: Path) -> None:
    assert layout.arrange(["a", "b"], lambda s: s) == [["a", "b"]]


def _interrupted_in_two_windows(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> None:
    now = time.time()
    for n, session_id in enumerate(["s1", "s2", "s3"]):
        repo = isolated_home / session_id
        repo.mkdir()
        registry.SessionRecord(
            session_id=session_id,
            cwd=str(repo),
            started_at=now - 60,
            ended_at=now - 10 + n,
            end_reason="other",
        ).save()
    _save([["s3", "s1"], ["s2"]], now - 30)
    monkeypatch.setattr(restore.claude, "executable", lambda: "claude")


def _opened_sessions(backend: LayoutBackend) -> list[tuple[list[str | None], str]]:
    def session_of(command: str) -> str | None:
        found = [r for r in runs.all_records() if r.run_id in command]
        return found[0].session_id if len(found) == 1 else None

    return [([session_of(c) for c in cmds], target) for cmds, target in backend.opened]


@pytest.mark.parametrize("caller_window_tabs", [None, 2])
def test_restore_reopens_each_window_in_order(
    monkeypatch: pytest.MonkeyPatch,
    isolated_home: Path,
    caller_window_tabs: int | None,
) -> None:
    _interrupted_in_two_windows(monkeypatch, isolated_home)
    backend = LayoutBackend([], caller_window_tabs)
    monkeypatch.setattr("cc_tty.terminals.backend", lambda: backend)

    assert main(["restore"]) == 0

    assert _opened_sessions(backend) == [
        (["s3", "s1"], "new-window"),
        (["s2"], "new-window"),
    ]
    assert not backend.focused_caller
    assert all("--resume" in r.command for r in runs.all_records())


def test_sessions_chosen_by_name_keep_their_windows_and_order(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> None:
    _interrupted_in_two_windows(monkeypatch, isolated_home)
    backend = LayoutBackend([])
    monkeypatch.setattr("cc_tty.terminals.backend", lambda: backend)

    assert main(["restore", "s2", "s3"]) == 0

    assert _opened_sessions(backend) == [(["s3"], "new-window"), (["s2"], "new-window")]


def test_restore_fills_a_window_holding_only_the_caller(
    monkeypatch: pytest.MonkeyPatch,
    isolated_home: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _interrupted_in_two_windows(monkeypatch, isolated_home)
    backend = LayoutBackend([], caller_window_tabs=1)
    monkeypatch.setattr("cc_tty.terminals.backend", lambda: backend)

    assert main(["restore"]) == 0

    assert _opened_sessions(backend) == [
        (["s3", "s1"], "current-window"),
        (["s2"], "new-window"),
    ]
    assert backend.focused_caller
    assert capsys.readouterr().out.strip() == (
        "Restoring 2 tab(s) in the current window, 1 tab(s) in 1 new window(s)."
    )


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("new-window", [(["s3", "s1"], "new-window"), (["s2"], "new-window")]),
        ("current-window", [(["s3", "s1", "s2"], "current-window")]),
    ],
)
def test_restore_explicit_target_wins(
    monkeypatch: pytest.MonkeyPatch,
    isolated_home: Path,
    target: str,
    expected: list[tuple[list[str], str]],
) -> None:
    _interrupted_in_two_windows(monkeypatch, isolated_home)
    backend = LayoutBackend([], caller_window_tabs=1)
    monkeypatch.setattr("cc_tty.terminals.backend", lambda: backend)

    assert main(["restore", "--target", target]) == 0

    assert _opened_sessions(backend) == expected
    assert backend.focused_caller == (target == "current-window")


def test_restore_keeps_new_windows_when_the_caller_window_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> None:
    _interrupted_in_two_windows(monkeypatch, isolated_home)
    backend = LayoutBackend([])

    def unreadable() -> int | None:
        raise subprocess.TimeoutExpired("osascript", 30)

    monkeypatch.setattr(backend, "caller_window_tabs", unreadable)
    monkeypatch.setattr("cc_tty.terminals.backend", lambda: backend)

    assert main(["restore"]) == 0

    assert [target for _, target in backend.opened] == ["new-window", "new-window"]


def test_stop_hook_snapshots_in_the_background(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[float] = []
    monkeypatch.setattr(layout, "snapshot_soon", lambda *a: calls.append(1) or True)
    monkeypatch.setattr("sys.stdin", io.StringIO("{}"))

    assert main(["hook", "stop"]) == 0

    assert calls == [1]


def test_hooks_leave_the_snapshots_to_a_running_watcher(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[float] = []
    monkeypatch.setattr(layout, "snapshot_soon", lambda *a: calls.append(1) or True)
    monkeypatch.setattr("cc_tty.waiting.lock.is_watching", lambda: True)
    monkeypatch.setattr("sys.stdin", io.StringIO("{}"))

    assert main(["hook", "stop"]) == 0

    assert calls == []


def test_snapshot_soon_is_rate_limited(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> None:
    spawned: list[tuple[str, ...]] = []
    monkeypatch.setattr(layout, "snapshot_soon", real_snapshot_soon)
    monkeypatch.setattr(selfcmd, "detached", lambda *args: spawned.append(args))

    assert layout.snapshot_soon()
    assert not layout.snapshot_soon()
    assert spawned == [("snapshot",)]
