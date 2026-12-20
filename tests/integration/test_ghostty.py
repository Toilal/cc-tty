"""cc-tty against a real Ghostty (see conftest.py).

Run: `CC_TTY_INTEGRATION=1 dbus-run-session -- uv run pytest tests/integration`.
"""

from __future__ import annotations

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

from cc_tty import attention, registry
from cc_tty.terminals.ghostty import a11y, linux
from tests.integration.conftest import LINUX, Ghostty, color_share, wait_for

MIN_SHARE = 0.05


def _visible(ghostty: Ghostty, name: str, color: str) -> float:
    shot = ghostty.screenshot(name)
    return color_share(shot, color)


def test_open_tab_starts_a_named_session_in_the_repository(ghostty: Ghostty) -> None:
    repo = ghostty.repo("alpha")
    ghostty.paint("alpha", "#d03070")

    ghostty.cli("open-tab", str(repo), "--prompt=- say hi")

    started = ghostty.started("alpha")
    assert started["argv"] == ["--name", "alpha", "--", "- say hi"]
    assert os.path.realpath(started["cwd"]) == os.path.realpath(repo)
    if LINUX:
        assert started["terminal_id"]
    assert wait_for(
        lambda: _visible(ghostty, "open-tab", "#d03070") > MIN_SHARE,
        15,
        "the new tab to show its session",
    )


def test_a_second_session_on_the_same_repository_is_numbered(ghostty: Ghostty) -> None:
    repo = ghostty.repo("beta")
    ghostty.cli("open-tab", str(repo))
    ghostty.started("beta")

    ghostty.cli("open-tab", str(repo))

    assert ghostty.started("beta2")["argv"] == ["--name", "beta2"]
    listed = json.loads(ghostty.cli("ps", "--repo", str(repo), "--json").stdout)
    assert sorted(s["name"] for s in listed) == ["beta", "beta2"]
    assert all(s["in_supported_terminal"] for s in listed)


def test_focus_brings_a_session_to_the_front(ghostty: Ghostty) -> None:
    for name, color in (("gamma", "#20a040"), ("delta", "#2050d0")):
        ghostty.paint(name, color)
        ghostty.cli("open-tab", str(ghostty.repo(name)))
        ghostty.started(name)
    wait_for(
        lambda: _visible(ghostty, "focus-before", "#2050d0") > MIN_SHARE,
        15,
        "the last tab to show",
    )

    ghostty.cli("focus", "gamma")

    assert wait_for(
        lambda: _visible(ghostty, "focus-after", "#20a040") > MIN_SHARE,
        15,
        "the focused session to show",
    )


def test_close_closes_the_tab_and_stops_the_session(ghostty: Ghostty) -> None:
    ghostty.cli("open-tab", str(ghostty.repo("epsilon")))
    pid = ghostty.started("epsilon")["pid"]

    ghostty.cli("close", "epsilon")

    def gone() -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        return False

    assert wait_for(gone, 15, "the session to stop")
    names = json.loads(ghostty.cli("ps", "--json").stdout)
    assert "epsilon" not in {s["name"] for s in names}


def test_restore_reopens_interrupted_sessions_in_a_new_window(
    ghostty: Ghostty, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", ghostty.env["XDG_STATE_HOME"])
    now = time.time()
    ids = [f"restore{n}-0000-0000-0000-000000000000" for n in range(3)]
    for n, session_id in enumerate(ids):
        record = registry.SessionRecord(
            session_id=session_id,
            cwd=str(ghostty.repo(f"zeta{n}")),
            started_at=now - 60,
            ended_at=now - 5 + n,
            end_reason="other",
        )
        record.save()

    ghostty.cli("restore")

    names = {f"resumed-{i[:8]}" for i in ids}
    wait_for(lambda: names <= ghostty.started_names(), 30, "every session to resume")
    for name in names:
        assert ghostty.started(name)["argv"][0] == "--resume"
    if LINUX:
        windows = wait_for(
            lambda: [w for w in ghostty.windows() if len(w["tabs"]) == 3],
            15,
            "a window holding the three sessions",
        )
        assert len(ghostty.windows()) == 1
        assert {t.lstrip("✳ ") for t in windows[0]["tabs"]} == names
    ghostty.screenshot("restore")


def test_a_tab_just_opened_is_found_by_its_name(ghostty: Ghostty) -> None:
    for n in range(10):
        name = f"fresh{n}"
        ghostty.cli("open-tab", str(ghostty.repo(name)))
        ghostty.started(name)
        assert ghostty.cli("focus", name, check=False).returncode == 0, name


@pytest.mark.skipif(
    not LINUX, reason="macOS opens every tab in one script, in the front window"
)
def test_tabs_open_in_the_callers_window_while_the_focus_moves(
    ghostty: Ghostty,
) -> None:
    ghostty.cli("open-tab", str(ghostty.repo("home")), "--window")
    home = ghostty.started("home")
    ghostty.cli("open-tab", str(ghostty.repo("away")), "--window")
    ghostty.started("away")
    wait_for(lambda: len(ghostty.windows()) == 2, 15, "two windows")
    near = [f"near-{letter}" for letter in "abcdef"]
    plan = json.dumps([{"dir": str(ghostty.repo(name))} for name in near])

    opening = subprocess.Popen(
        [sys.executable, "-m", "cc_tty", "open-tabs", "-"],
        env={**ghostty.env, "GHOSTTY_SURFACE_ID": home["terminal_id"]},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    assert opening.stdin is not None
    opening.stdin.write(plan)
    opening.stdin.close()
    wait_for(
        lambda: any(len(w["tabs"]) > 1 for w in ghostty.windows()),
        15,
        "the first new tab in the caller's window",
    )
    ghostty.cli("focus", "away")
    assert opening.wait(60) == 0, opening.stdout.read() if opening.stdout else ""

    for name in near:
        ghostty.started(name)
    windows = wait_for(
        lambda: [w for w in ghostty.windows() if len(w["tabs"]) == 1 + len(near)],
        15,
        "the caller's window holding the new tabs",
    )
    assert [t.lstrip("✳ ") for t in windows[0]["tabs"]] == ["home", *near]
    everywhere = [t.lstrip("✳ ") for w in ghostty.windows() for t in w["tabs"]]
    assert sorted(t for t in everywhere if t in near) == near
    ghostty.screenshot("tabs-in-the-callers-window")


@pytest.fixture
def read_tabs(
    ghostty: Ghostty, monkeypatch: pytest.MonkeyPatch
) -> Callable[[], list[str]]:
    """Reads the only window's tabs from one process all along, as the watcher does."""
    monkeypatch.setenv(
        "DBUS_SESSION_BUS_ADDRESS", ghostty.env["DBUS_SESSION_BUS_ADDRESS"]
    )
    assert ghostty.pid is not None
    pid = ghostty.pid

    def read() -> list[str]:
        (window,) = a11y.windows(pid) or [{"tabs": []}]
        return [t.lstrip("✳ ") for t in window["tabs"]]

    return read


@pytest.mark.skipif(not LINUX, reason="the accessibility tree is Linux's")
def test_tabs_never_shown_are_read(
    ghostty: Ghostty, read_tabs: Callable[[], list[str]]
) -> None:
    ghostty.cli("open-tab", str(ghostty.repo("home")), "--window")
    surface = int(ghostty.started("home")["terminal_id"], 16)
    names = [f"quick{n}" for n in range(5)]
    for name in names:
        command = f"['-e', '/bin/bash', '-c', 'exec claude --name {name}']"
        subprocess.run(
            [
                "gdbus", "call", "--session", "--dest", linux.DBUS_NAME,
                "--object-path", linux.DBUS_PATH,
                "--method", "org.gtk.Actions.Activate",
                "new-tab", f"[<(uint64 {surface}, {command})>]", "{}",
            ],
            env=ghostty.env,
            check=True,
            capture_output=True,
            timeout=20,
        )  # fmt: skip

    ghostty.started(names[-1])
    wait_for(lambda: names[-1] in read_tabs(), 15, "the shown tab's title")

    assert set(names) - ghostty.started_names(), "every tab was shown"
    assert len(read_tabs()) == 1 + len(names)
    assert (read_tabs()[0], read_tabs()[-1]) == ("home", names[-1])


@pytest.mark.skipif(not LINUX, reason="the accessibility tree is Linux's")
def test_a_tab_bar_is_followed_as_it_comes_and_goes(
    ghostty: Ghostty, read_tabs: Callable[[], list[str]]
) -> None:
    ghostty.cli("open-tab", str(ghostty.repo("home")), "--window")
    ghostty.started("home")
    assert len(read_tabs()) <= 1

    for _ in range(2):
        ghostty.cli("open-tab", str(ghostty.repo("next")))
        wait_for(lambda: read_tabs() == ["home", "next"], 20, "the bar's two tabs")
        ghostty.cli("close", "next")
        wait_for(lambda: len(read_tabs()) <= 1, 20, "the bar to go")


def test_split_opens_a_pane_beside_the_focused_one(ghostty: Ghostty) -> None:
    ghostty.paint("left", "#c04020")
    ghostty.paint("right", "#2040c0")
    ghostty.cli("open-tab", str(ghostty.repo("left")))
    ghostty.started("left")
    # A session started in Ghostty sets it up, while it runs, as Claude Code's
    # session-start hook does: the split needs no restart of Ghostty.
    in_ghostty = {"TERM_PROGRAM": "ghostty", "GHOSTTY_SURFACE_ID": "0x1"}
    payload = {"session_id": "setup-check", "cwd": str(ghostty.repo("left"))}
    ghostty.cli("hook", "session-start", env=in_ghostty, stdin=json.dumps(payload))

    ghostty.cli("split", "right", str(ghostty.repo("right")))

    ghostty.started("right")

    def both_sides() -> bool:
        shot = ghostty.screenshot("split-right")
        return all(color_share(shot, c) > MIN_SHARE / 2 for c in ("#c04020", "#2040c0"))

    assert wait_for(both_sides, 15, "both panes to show")


def _records(ghostty: Ghostty) -> list[dict[str, Any]]:
    runs_dir = Path(ghostty.env["XDG_STATE_HOME"]) / "cc-tty" / "runs"
    return [json.loads(p.read_text()) for p in runs_dir.glob("*.json")]


def _claude_tabs(ghostty: Ghostty, session_ids: list[str]) -> list[dict[str, Any]]:
    """The running tab records of these sessions, once all of them follow theirs."""
    found = {
        r["session_id"]: r
        for r in _records(ghostty)
        if r["kind"] == "claude" and r["ended_at"] is None
    }
    return [found[sid] for sid in session_ids] if set(session_ids) <= set(found) else []


def _restore_report(
    ghostty: Ghostty, done: subprocess.CompletedProcess[str], expected: list[str]
) -> str:
    """What restore said and left behind, for a resume that never came."""
    lines = [
        f"restore stdout: {done.stdout.strip()}",
        f"restore stderr: {done.stderr.strip()}",
        f"expected: {sorted(expected)}",
        f"started: {sorted(ghostty.started_names())}",
    ]
    for record in sorted(_records(ghostty), key=lambda r: r.get("created_at") or 0):
        lines.append(f"run record: {json.dumps(record, sort_keys=True)}")
    rejected = Path(ghostty.env["XDG_STATE_HOME"]) / "cc-tty" / "rejected.log"
    if rejected.exists():
        lines.append(f"rejected.log: {rejected.read_text()}")
    return "\n".join(lines)


def test_restore_puts_tabs_back_in_their_order(
    ghostty: Ghostty, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", ghostty.env["XDG_STATE_HOME"])
    names = ["ord-a", "ord-b", "ord-c"]
    started = []
    for name in names:
        ghostty.cli("open-tab", str(ghostty.repo(name)))
        started.append(ghostty.started(name))
    ids = [s["session_id"] for s in started]

    snapshot = json.loads(ghostty.cli("snapshot").stdout)
    assert any(
        [sid for sid in window if sid in ids] == ids for window in snapshot["windows"]
    ), snapshot

    # No hook records these sessions (as on an account whose Claude Code does not
    # run cc-tty): the tabs' own records do.
    wait_for(
        lambda: _claude_tabs(ghostty, ids), 15, "the tabs to follow their sessions"
    )
    ghostty.crash()
    # Each tab records its end as it dies: a restore run before that sees the tab
    # still open and leaves it alone.
    wait_for(
        lambda: all(
            r["end_reason"] == "signal"
            for r in _records(ghostty)
            if r["kind"] == "claude" and r["session_id"] in ids
        ),
        10,
        "the tabs to be recorded as interrupted",
    )

    done = ghostty.cli("restore")

    resumed = [f"resumed-{sid[:8]}" for sid in ids]
    try:
        wait_for(lambda: set(resumed) <= ghostty.started_names(), 60, "every resume")
    except AssertionError as timeout:
        pytest.fail(f"{timeout}\n{_restore_report(ghostty, done, resumed)}")

    def back_in_order() -> bool:
        after = json.loads(ghostty.cli("snapshot").stdout)
        return any(
            [sid for sid in window if sid in ids] == ids for window in after["windows"]
        )

    assert wait_for(back_in_order, 15, "the tabs back in their order")
    ghostty.screenshot("restore-order")


def test_a_command_tab_is_restored_and_under_control(ghostty: Ghostty) -> None:
    repo = ghostty.repo("dev-server")
    paint = "printf '\\033]11;#30a0a0\\a\\033[2J'; sleep 600"

    ghostty.cli("open-tab", str(repo), "--run", paint, "--name", "dev")

    def running() -> dict[str, Any] | None:
        return next(
            (r for r in _records(ghostty) if r["name"] == "dev" and r["pid"]), None
        )

    record = wait_for(running, 15, "the command tab to start")
    assert wait_for(
        lambda: color_share(ghostty.screenshot("run-tab"), "#30a0a0") > MIN_SHARE,
        15,
        "the command to paint its tab",
    )
    listed = json.loads(ghostty.cli("ps", "--json").stdout)
    assert any(s["kind"] == "command" and s["name"] == "▶ dev" for s in listed)
    snapshot = json.loads(ghostty.cli("snapshot").stdout)
    assert any(f"run:{record['run_id']}" in w for w in snapshot["windows"]), snapshot

    ghostty.crash()
    wait_for(
        lambda: (
            next(r for r in _records(ghostty) if r["name"] == "dev")["end_reason"]
            == "signal"
        ),
        10,
        "the tab to be recorded as interrupted",
    )

    ghostty.cli("restore")

    restarted = wait_for(
        lambda: next(
            (
                r
                for r in _records(ghostty)
                if r["name"] == "dev" and r["pid"] != record["pid"] and r["pid"]
            ),
            None,
        ),
        60,
        "the command tab to restart",
    )

    assert wait_for(
        lambda: _visible(ghostty, "run-tab-restored", "#30a0a0") > MIN_SHARE,
        30,
        "the restarted command to paint its tab",
    )

    ghostty.cli("close", "dev")

    wait_for(
        lambda: (
            next(r for r in _records(ghostty) if r["name"] == "dev")["end_reason"]
            == "closed"
        ),
        10,
        "the tab to be closed for good",
    )
    assert restarted["run_id"] == record["run_id"]


def test_quitting_claude_closes_its_tab(ghostty: Ghostty) -> None:
    ghostty.cli("open-tab", str(ghostty.repo("quitter")))
    session = ghostty.started("quitter")
    record = wait_for(
        lambda: next(
            (r for r in _records(ghostty) if r["name"] == "quitter" and r["pid"]), None
        ),
        15,
        "the tab's record",
    )

    def titled_quitter() -> bool:
        return any(
            "quitter" in title
            for window in ghostty.windows()
            for title in [window["title"], *window["tabs"]]
        )

    if LINUX:
        wait_for(titled_quitter, 15, "the tab to show its session")

    # The fake exits 0 on SIGTERM, as Claude does on /exit.
    os.kill(session["pid"], signal.SIGTERM)

    def gone(pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        return False

    assert wait_for(lambda: gone(record["pid"]), 15, "the tab's launcher to exit")
    if LINUX:
        assert wait_for(lambda: not titled_quitter(), 15, "the tab to close")


def _watcher_report(ghostty: Ghostty, session_ids: list[str]) -> str:
    """What the watcher saw and decided, for a mark or a move that never came."""
    lines = [f"waiting log: {ghostty.cli('waiting', 'log', '--full').stdout.strip()}"]
    lines += [f"{sid}: {attention.recorded(sid)}" for sid in session_ids]
    lines.append(f"watching: {ghostty.watching()}")
    if LINUX:
        lines.append(f"windows: {ghostty.windows()}")
    return "\n".join(lines)


def test_waiting_to_brings_a_session_to_the_front_and_the_watcher_marks_it_visited(
    ghostty: Ghostty, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", ghostty.env["XDG_STATE_HOME"])
    ids = {}
    for name, color in (("asker", "#b06020"), ("busy", "#6030b0")):
        ghostty.paint(name, color)
        ghostty.cli("open-tab", str(ghostty.repo(name)))
        ids[name] = ghostty.started(name)["session_id"]
    asker, busy = ids["asker"], ids["busy"]
    wait_for(
        lambda: _visible(ghostty, "waiting-before", "#6030b0") > MIN_SHARE,
        15,
        "the last tab to show",
    )
    # Linux's test display has no window manager to give a window the keyboard:
    # presenting the session's window does.
    ghostty.cli("focus", "busy")

    def visited(session_id: str) -> bool:
        found = attention.recorded(session_id)
        return found is not None and found.served

    def awaited(what: str, predicate: Callable[[], Any]) -> None:
        try:
            wait_for(predicate, 20, what)
        except AssertionError as timeout:
            pytest.fail(f"{timeout}\n{_watcher_report(ghostty, [asker, busy])}")

    # As the mod does when a session's state changes: the watcher starts with it.
    ghostty.cli("signal", "working", "--session", busy, "--auto-switch", "off")
    ghostty.cli("signal", "waiting", "--session", asker, "--auto-switch", "off")
    awaited("the watcher to see the user in a session", lambda: visited(busy))
    assert not visited(asker)

    ghostty.cli("waiting", "to", asker, "--from", busy)

    awaited(
        "the session waiting to show",
        lambda: _visible(ghostty, "waiting-to", "#b06020") > MIN_SHARE,
    )
    awaited("the watcher to mark the session reached visited", lambda: visited(asker))
