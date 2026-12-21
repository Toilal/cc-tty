"""Codex tabs of the shared daemon in the commands, the band, the bell, the queue
and the hand-overs, as Claude Code's."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from cc_tty import attention, codex, codex_turns, idle, procs, sessions, shared_codex
from cc_tty.cli import build_parser, main
from cc_tty.commands import statusline
from cc_tty.terminals.ghostty import linux
from cc_tty.waiting import files, roster, watcher
from tests.test_codex_tabs import NOW, daemon, machine, shown
from tests.test_delegate import _write_live_session

__all__ = ["daemon", "machine"]

PLUGIN = Path(__file__).parent.parent / "plugin"
T0 = NOW + 1000


class Desktop:
    def __init__(self) -> None:
        self.focused: str | None = None
        self.visited: list[str | None] = []
        self.rung: list[int] = []
        self.idle = 0.0

    def focused_title(self) -> str | None:
        return self.focused

    def focus(self, session: sessions.Session, **_: object) -> bool:
        self.visited.append(session.name)
        self.focused = session.name
        return True

    def layout(self) -> list[list[str]]:
        return []


@pytest.fixture
def desktop(monkeypatch) -> Desktop:
    found = Desktop()
    monkeypatch.setattr(idle, "seconds", lambda: found.idle)
    monkeypatch.setattr(attention, "ring", lambda pid: found.rung.append(pid) or True)
    monkeypatch.setattr("cc_tty.terminals.backend", lambda: found)
    return found


@pytest.fixture
def hooks(monkeypatch, isolated_home):
    """The hooks of a daemon that runs, each at a time given."""
    server = [os.getpid(), procs.proc_start(os.getpid())]
    # The working copy may hold `.codex`: the daemon's home is the user's.
    monkeypatch.delenv("CODEX_HOME", raising=False)

    def send(event: str, thread: str, at: float = T0, turn: str = "one") -> None:
        with monkeypatch.context() as patch:
            patch.setattr(
                procs,
                "_codex_parent",
                lambda: (*server, ["app-server", "--listen", "unix://"]),
            )
            clock = {
                "clock_gettime_ns": time.clock_gettime_ns,
                "CLOCK_MONOTONIC": time.CLOCK_MONOTONIC,
            }
            patch.setattr(
                shared_codex, "time", SimpleNamespace(time=lambda: at, **clock)
            )
            payload = {"hook_event_name": event, "session_id": thread}
            codex.record({**payload, "turn_id": turn, "cwd": "/"})

    send.server = server  # type: ignore[attr-defined]
    return send


@pytest.fixture
def tab(machine, daemon):
    """A Codex tab of the shared daemon, its conversation known."""
    machine.client(10)
    thread = daemon.thread(machine.repo)
    shown()
    return thread


def state_of(thread: str) -> str | None:
    found = attention.all_recorded().get("codex_" + thread)
    return found.state if found else None


def test_the_hooks_of_the_daemon_tell_the_state_of_its_tab(
    tab, hooks, capsys, monkeypatch
) -> None:
    assert state_of(tab) is None
    seen = []
    for event in ("UserPromptSubmit", "PermissionRequest", "PostToolUse", "Stop"):
        hooks(event, tab)
        seen.append(state_of(tab))
    assert seen == ["working", "waiting", "working", "done"]
    hooks("UserPromptSubmit", tab, turn="two")
    assert main(["ps", "--json"]) == 0
    [row] = json.loads(capsys.readouterr().out)
    assert (row["state"], row["agent"]) == ("working", "codex")
    # Another daemon knows nothing of the turn its predecessor ran.
    hooks.server[1] = "gone"
    hooks("UserPromptSubmit", tab, turn="three")
    path = next((attention._dir() / "codex").glob("*.json"))
    assert json.loads(path.read_text())["state"] == "working"
    journals = shared_codex.state.state_dir() / "codex" / "shared"
    for journal in journals.glob("*/*/*.jsonl"):
        journal.write_text(
            re.sub(r'"server": "[^"]*"', '"server": "1:x"', journal.read_text())
        )
    shared_codex._cursor.cache_clear()
    assert state_of(tab) == ""


def test_a_tab_of_unknown_conversation_is_in_no_known_state(
    machine, daemon, hooks, desktop
) -> None:
    machine.client(10)
    machine.client(11)
    thread = daemon.thread(machine.repo)
    hooks("UserPromptSubmit", thread)
    watcher.Watcher(desktop).tick(T0)
    listed = json.loads(roster.roster_path().read_text())
    assert [(e["name"], e["state"]) for e in listed] == [("api", ""), ("api2", "")]


def test_ps_lists_both_agents_with_their_names_agents_and_tabs(
    machine, isolated_home, capsys
) -> None:
    _write_live_session(isolated_home / ".claude", "c", machine.repo, name="api")
    machine.client(10)
    machine.env[os.getpid(), "TERM_PROGRAM"] = "ghostty"
    machine.env[os.getpid(), "GHOSTTY_SURFACE_ID"] = "0x9"
    assert main(["ps"]) == 0
    header, *rows = capsys.readouterr().out.splitlines()
    columns = header.split()
    cells = [dict(zip(columns, row.replace("*", " ").split())) for row in rows]
    assert [(c["NAME"], c["AGENT"], c["TERMINAL"]) for c in cells] == [
        ("api", "claude", "yes"),
        ("api2", "codex", "yes"),
    ]
    assert main(["ps", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [(e["agent"], e["terminal_id"]) for e in listed] == [
        ("claude", "0x9"),
        ("codex", "0x10"),
    ]


def test_ps_marks_the_codex_it_runs_in(tab, machine, monkeypatch, capsys) -> None:
    machine.client(11)
    monkeypatch.setenv("CODEX_THREAD_ID", tab)
    assert main(["ps"]) == 0
    marked = [r for r in capsys.readouterr().out.splitlines() if r.startswith("*")]
    assert [row.split()[1] for row in marked] == ["api"]


def test_focus_and_next_reach_a_codex_of_the_daemon(
    tab, machine, hooks, monkeypatch, capsys
) -> None:
    presented: list[str] = []
    backend = linux.LinuxBackend()
    monkeypatch.setattr(backend, "present_surface", presented.append)
    monkeypatch.setattr("cc_tty.terminals.backend", lambda: backend)
    assert main(["focus", "api"]) == 0
    assert presented == ["0x10"]
    hooks("UserPromptSubmit", tab)
    hooks("Stop", tab)
    monkeypatch.setenv("CODEX_THREAD_ID", tab)
    assert main(["next"]) == 0
    assert "No session is waiting" in capsys.readouterr().out
    monkeypatch.delenv("CODEX_THREAD_ID")
    assert main(["next"]) == 0
    assert "'api' finished its turn" in capsys.readouterr().out
    assert presented == ["0x10", "0x10"]
    assert main(["next"]) == 0
    assert "No session is waiting" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("status", "event", "said"),
    [
        ("active", None, "turn at work goes on"),
        ("idle", "UserPromptSubmit", None),
        (None, "UserPromptSubmit", "turn at work goes on"),
        (None, "PermissionRequest", "turn at work goes on"),
        (None, "Stop", None),
    ],
)
def test_close_says_that_a_turn_goes_on_in_the_daemon(
    tab, machine, daemon, hooks, monkeypatch, capsys, status, event, said
) -> None:
    machine.client(11, "resume", other := daemon.thread(machine.repo, NOW - 9))
    if event:
        hooks("UserPromptSubmit", tab)
        hooks(event, tab)
    if status:
        daemon.threads[0]["status"] = {"type": status}
    signalled: list[int] = []
    monkeypatch.setattr(procs, "tab_processes", lambda pid: [pid * 100])
    monkeypatch.setattr(linux.os, "kill", lambda pid, _: signalled.append(pid))
    monkeypatch.setattr("cc_tty.terminals.backend", linux.LinuxBackend)
    assert main(["close", "api"]) == 0
    assert signalled == [1000, 10]
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    assert ("goes on in Codex's daemon" in lines[0]) is bool(said)
    assert said is None or said in lines[0]
    assert daemon.asked("turn/interrupt") == []
    del machine.alive[10]
    assert [key for key, _ in shown().values()] == ["codex_" + other]


def test_close_tells_of_a_turn_in_a_conversation_opened_since(
    tab, machine, daemon, presence, desktop, capsys
) -> None:
    daemon.threads[0]["status"] = {"type": "idle"}
    presence(machine.repo, tab, 5)
    desktop.close = lambda session, closing: True  # type: ignore[attr-defined]
    assert main(["close", "api"]) == 0
    assert "A turn at work in it goes on" in capsys.readouterr().out


@pytest.mark.parametrize("caller", ["subagent", "elsewhere"])
def test_a_codex_that_no_tab_shows_closes_no_tab_of_its_repository(
    tab, machine, monkeypatch, capsys, desktop, caller
) -> None:
    monkeypatch.setenv("CODEX_THREAD_ID", str(uuid4()))
    monkeypatch.chdir(machine.repo if caller == "subagent" else machine.repo.parent)
    desktop.close = lambda session, closing: closing() or True  # type: ignore[attr-defined]
    assert main(["close", "api"]) == (1 if caller == "subagent" else 0)
    refused = "may be the one running this" in capsys.readouterr().err
    assert refused is (caller == "subagent")


@pytest.mark.parametrize("order", ["tabs", "waiting", "oldest", "newest"])
def test_the_footer_shows_the_band_of_the_claude_tabs(
    machine, daemon, isolated_home, hooks, desktop, monkeypatch, order
) -> None:
    web = isolated_home / "web"
    web.mkdir()
    machine.client(10)
    machine.client(11, cwd=web)
    threads = [daemon.thread(machine.repo), daemon.thread(web, NOW + 12)]
    _write_live_session(isolated_home / ".claude", "c", machine.repo, name="mine")
    machine.env[os.getpid(), "TERM_PROGRAM"] = "ghostty"
    shown()
    hooks("UserPromptSubmit", threads[1])
    hooks("PermissionRequest", threads[1])
    roster.set_order(order)
    watcher.Watcher(desktop).tick(T0)
    band = json.loads(roster.roster_path().read_text())
    assert {e["name"] for e in band} == {"mine", "api", "web"}
    assert not any("odex" in e["name"] for e in band)

    monkeypatch.setattr(statusline.watcher, "is_watching", lambda: True)
    monkeypatch.setattr(statusline, "columns", lambda: 200)
    used = []
    draw = statusline._neighbours
    monkeypatch.setattr(
        statusline, "_neighbours", lambda n, *rest: used.append(n) or draw(n, *rest)
    )
    for thread, cwd in zip(threads, (machine.repo, web)):
        snapshot = {"thread": {"id": thread, "workspace": {"cwd": str(cwd)}}}
        statusline.respond(
            "resources/read",
            {
                "uri": statusline.URI,
                "_meta": {"com.openai/codex-statusline-state": snapshot},
            },
        )
    assert used == [[e["name"] for e in band]] * 2


def test_waiting_names_a_codex_as_the_band_does(tab, hooks, desktop, capsys) -> None:
    hooks("UserPromptSubmit", tab)
    hooks("PermissionRequest", tab)
    assert main(["waiting"]) == 0
    assert re.search(r"^  api: approval requested", capsys.readouterr().out, re.M)


def _options(notify: str, auto_switch: str) -> None:
    line = ["waiting", "start", "--session", "claude-id", "--order", "tabs"]
    options = ["--auto-switch", auto_switch, "--delay", "3", "--notify", notify]
    assert main([*line, *options]) == 0


@pytest.mark.parametrize(
    ("notify", "rung"), [(None, 1), ("all", 1), ("questions", 0), ("off", 0)]
)
def test_a_finished_codex_turn_rings_and_joins_the_queue(
    tab, hooks, desktop, notify, rung
) -> None:
    if notify:
        _options(notify, "off")
    hooks("UserPromptSubmit", tab)
    watching = watcher.Watcher(desktop)
    watching.tick(T0)
    assert desktop.rung == []
    hooks("Stop", tab)
    for offset in range(3):
        watching.tick(T0 + offset)
    # Nor does the watcher that takes over ring again.
    watcher.Watcher(desktop).tick(T0 + 4)
    assert desktop.rung == [10] * rung
    queued = roster.queue(sessions.live(), attention.all_recorded())
    assert [entry.name for entry in queued] == ["api"]
    assert json.loads(roster.roster_path().read_text())[0]["queued"]


def test_a_turn_ended_in_silence_does_not_ring_once_notify_changes(
    tab, hooks, desktop
) -> None:
    _options("off", "off")
    watching = watcher.Watcher(desktop)
    hooks("UserPromptSubmit", tab)
    hooks("Stop", tab)
    watching.tick(T0)
    _options("all", "off")
    watching.tick(T0 + 1)
    assert desktop.rung == []


@pytest.mark.parametrize(
    ("notify", "settled", "rung"),
    [("all", True, 0), ("all", False, 1), ("questions", False, 1), ("off", False, 0)],
)
def test_an_approval_rings_once_it_has_lasted(
    tab, hooks, desktop, notify, settled, rung
) -> None:
    _options(notify, "off")
    watching = watcher.Watcher(desktop)
    hooks("UserPromptSubmit", tab)
    hooks("PermissionRequest", tab, at=T0)
    for offset in (0.1, 1.1, 1.9):
        watching.tick(T0 + offset)
        assert desktop.rung == []
    if settled:
        hooks("PostToolUse", tab, at=T0 + 1.95)
    for offset in (2.1, 3.1, 4.1):
        watching.tick(T0 + offset)
    assert desktop.rung == [10] * rung


@pytest.mark.parametrize(
    ("status", "rung"),
    [
        ({"type": "active", "activeFlags": []}, 0),
        ({"type": "active", "activeFlags": ["waitingOnApproval"]}, 1),
        ({"type": "idle"}, 0),
        (None, 1),
        ("left", 1),
        ("absent", 1),
    ],
)
def test_an_approval_settled_while_its_command_runs_does_not_ring(
    tab, machine, daemon, presence, isolated_home, hooks, desktop, status, rung
) -> None:
    daemon.threads[0]["status"] = {"type": "active", "activeFlags": []}
    if status == "left":
        presence(machine.repo, tab, 5)
    elif status == "absent":
        control = isolated_home / ".codex" / "app-server-control"
        (control / "app-server-control.sock").unlink()
    else:
        daemon.threads[0]["status"] = status
    watching = watcher.Watcher(desktop)
    hooks("UserPromptSubmit", tab)
    hooks("PermissionRequest", tab, at=T0)
    for offset in range(5):
        watching.tick(T0 + offset)
    assert desktop.rung == [10] * rung


def test_an_approval_that_reaches_its_user_late_rings_once(
    tab, daemon, hooks, desktop, monkeypatch
) -> None:
    asked = []
    asks = codex_turns.asks
    monkeypatch.setattr(codex_turns, "asks", lambda s: asked.append(1) or asks(s))
    status = daemon.threads[0]["status"] = {"type": "active", "activeFlags": []}
    watching = watcher.Watcher(desktop)
    hooks("UserPromptSubmit", tab)
    hooks("PermissionRequest", tab, at=T0)
    for offset in range(5):
        watching.tick(T0 + offset)
    assert desktop.rung == []
    status["activeFlags"] = ["waitingOnApproval"]
    asked.clear()
    for offset in range(5, 9):
        watching.tick(T0 + offset)
    assert desktop.rung == [10]
    assert asked == [1]


def test_an_approval_rings_after_one_settled_without_a_word(
    tab, daemon, hooks, desktop
) -> None:
    status = daemon.threads[0]["status"] = {"type": "active", "activeFlags": []}
    watching = watcher.Watcher(desktop)
    hooks("UserPromptSubmit", tab)
    hooks("PermissionRequest", tab, at=T0)
    watching.tick(T0 + 3)
    status["activeFlags"] = ["waitingOnApproval"]
    hooks("PermissionRequest", tab, at=T0 + 4)
    watching.tick(T0 + 5)
    assert desktop.rung == []
    watching.tick(T0 + 7)
    assert desktop.rung == [10]


def test_approvals_settled_one_after_the_other_ring_nothing(
    tab, hooks, desktop
) -> None:
    watching = watcher.Watcher(desktop)
    hooks("UserPromptSubmit", tab)
    for offset in range(5):
        hooks("PermissionRequest", tab, at=T0 + offset)
        watching.tick(T0 + offset + 0.5)
        hooks("PostToolUse", tab, at=T0 + offset + 0.6)
    assert desktop.rung == []


def test_what_happened_before_the_tab_opened_waits_for_no_visit(
    machine, daemon, hooks, desktop
) -> None:
    thread = daemon.thread(machine.repo, NOW - 5000)
    hooks("UserPromptSubmit", thread, at=NOW)
    hooks("Stop", thread, at=NOW)
    machine.client(10, "resume", thread)
    watcher.Watcher(desktop).tick(T0)
    assert state_of(thread) == "done"
    assert desktop.rung == []
    assert not roster.queue(sessions.live(), attention.all_recorded())


@pytest.mark.parametrize(
    ("option", "event", "switched"),
    [
        ("all", "Stop", True),
        ("all", "PermissionRequest", False),
        ("questions", "Stop", False),
        ("questions", "PermissionRequest", False),
        ("off", "Stop", False),
        (None, "Stop", False),
        ("own", "Stop", True),
    ],
)
def test_the_switches_follow_the_options_of_the_claude_plugin(
    machine, daemon, isolated_home, hooks, desktop, option, event, switched
) -> None:
    web = isolated_home / "web"
    web.mkdir()
    machine.client(10)
    machine.client(11, cwd=web)
    here, there = daemon.thread(machine.repo), daemon.thread(web, NOW + 12)
    shown()
    if option:
        _options("all", "off" if option == "own" else option)
    hooks("UserPromptSubmit", here)
    hooks("UserPromptSubmit", there)
    hooks(event, there)
    attention.all_recorded()
    if option == "own":
        for thread in (here, there):
            name = ["--session", "codex_" + thread, "--auto-switch", "all"]
            assert main(["waiting", "start", *name]) == 0
        assert attention.options().auto_switch == "off"
    desktop.focused = "api"
    watching = watcher.Watcher(desktop)
    for offset in (1, 6, 11, 17):
        desktop.idle = offset
        watching.tick(T0 + offset)
    assert desktop.visited == (["web"] if switched else [])
    assert (files.read_pending() is None) or switched


def test_an_option_set_for_one_codex_outlasts_the_plugins(tab, hooks) -> None:
    hooks("UserPromptSubmit", tab)
    key = "codex_" + tab
    _options("all", "all")
    assert attention.recorded(key).auto_switch == "all"
    attention.set_options(key, "all")
    _options("all", "off")
    assert attention.recorded(key).auto_switch == "all"
    hooks("Stop", tab)
    assert attention.recorded(key).auto_switch == "all"
    assert attention.recorded(key).delay == 3
    attention.set_options(key, "questions")
    _options("all", "all")
    assert attention.recorded(key).auto_switch == "questions"


@pytest.mark.parametrize("event", ["SessionStart", "UserPromptSubmit", "Stop"])
@pytest.mark.parametrize("open_tabs", [0, 1])
def test_a_codex_of_the_daemon_starts_the_watcher(
    machine, hooks, monkeypatch, event, open_tabs
) -> None:
    started = []
    monkeypatch.setattr(watcher, "ensure_watching", lambda: started.append(1))
    for pid in range(open_tabs):
        machine.client(10 + pid)
    hooks(event, str(uuid4()))
    assert started == [1] * open_tabs


@pytest.fixture
def presence(hooks, monkeypatch):
    """A footer that showed a conversation `age` seconds ago."""
    server = ":".join(map(str, hooks.server))
    clock = SimpleNamespace(**{**vars(time), "time": lambda: T0})
    monkeypatch.setattr(shared_codex, "time", clock)

    def show(cwd: Path, thread: str, age: float) -> None:
        with monkeypatch.context() as patch:
            patch.setattr(shared_codex.time, "time", lambda: T0 - age)
            shown = {"id": thread, "workspace": {"cwd": str(cwd)}}
            shared_codex.presence(codex.home(), shown, server)

    return show


@pytest.fixture
def route(machine, capsys):
    def ask() -> tuple[list[str], bool]:
        assert main(["route", str(machine.repo)]) == 0
        found = json.loads(capsys.readouterr().out)
        return [s["name"] for s in found["sessions"]], found["codex_open"]

    return ask


@pytest.mark.parametrize(
    ("case", "offered"),
    [
        ("idle", True),
        ("active", False),
        ("silent", False),
        ("refused", False),
        ("unknown", False),
        ("local", False),
        ("left", False),
        ("displayed", True),
        ("footerless", True),
        ("another tab", True),
    ],
)
def test_an_open_codex_tab_is_offered_when_it_can_take_a_task(
    machine, daemon, isolated_home, presence, route, monkeypatch, case, offered
) -> None:
    _write_live_session(isolated_home / ".claude", "c", machine.repo, name="mine")
    monkeypatch.setattr("cc_tty.codex_turns.READ_SECONDS", 0.3)
    machine.client(10, *(["--no-daemon"] if case == "local" else []))
    kind = "active" if case == "active" else "idle"
    thread = daemon.thread(machine.repo, status={"type": kind})
    if case == "unknown":
        machine.client(11)
    shown()
    if case == "refused":
        daemon.refused.add(thread)
    daemon.silent = case == "silent"
    ages = {"left": 5, "displayed": 1, "another tab": T0 - NOW}
    if case in ages:
        presence(machine.repo, thread, ages[case])
    if case in ("left", "footerless"):
        presence(machine.repo, str(uuid4()), 1)
    found, mentioned = route()
    assert found == (["api", "mine"] if offered else ["mine"])
    assert mentioned is not offered


def test_a_task_starts_in_the_conversation_of_the_open_tab(
    tab, daemon, machine, capsys
) -> None:
    daemon.threads[0]["status"] = {"type": "idle"}
    daemon.results["turn/start"] = {"turn": {"id": "turn-1", "status": "inProgress"}}
    assert main(["start-turn", "codex_" + tab, "--prompt=--fix the login"]) == 0
    assert json.loads(capsys.readouterr().out) == {"turn": "turn-1"}
    text = {"type": "text", "text": "--fix the login"}
    assert daemon.asked("turn/start") == [{"threadId": tab, "input": [text]}]


@pytest.mark.parametrize(
    ("case", "why"),
    [
        ("busy", "a turn is at work"),
        ("unloaded", "it is not open"),
        ("error", "refused turn/start"),
        ("turnless", "told of no turn"),
        ("cut", "it may be at work on it"),
        ("absent", "does not answer"),
        ("closed", "its tab is closed"),
        ("left", "shows another conversation"),
    ],
)
def test_a_task_the_daemon_does_not_take_is_told(
    tab, daemon, machine, isolated_home, presence, capsys, case, why
) -> None:
    kind = {"busy": "active", "unloaded": "notLoaded"}.get(case, "idle")
    daemon.threads[0]["status"] = {"type": kind}
    if case == "error":
        daemon.replies["turn/start"] = {"message": "no"}
    if case == "cut":
        daemon.cut.add("turn/start")
    if case == "absent":
        control = isolated_home / ".codex" / "app-server-control"
        (control / "app-server-control.sock").unlink()
    if case == "closed":
        machine.alive.clear()
    if case == "left":
        presence(machine.repo, tab, 5)
    assert main(["start-turn", "codex_" + tab, "--prompt=fix"]) == 1
    said = capsys.readouterr()
    assert why in said.err
    assert not said.out


def _skill_commands(name: str) -> list[list[str]]:
    """The cc-tty command lines a Codex skill has the agent run."""
    text = (PLUGIN / "codex-skills" / name / "SKILL.md").read_text()
    shown = re.findall(r"`(?:python3 <skill-directory>\S*/)?cc-tty ([^`]+)`", text)
    return [line.split() for line in shown]


@pytest.mark.parametrize("agent", ["claude", "codex"])
def test_the_codex_skills_list_reach_and_close_a_tab_of_either_agent(
    tab, machine, isolated_home, desktop, monkeypatch, capsys, agent
) -> None:
    _write_live_session(isolated_home / ".claude", "c", machine.repo, name="mine")
    machine.env[os.getpid(), "TERM_PROGRAM"] = "ghostty"
    # Run by the Codex of another tab.
    machine.client(11, "resume", caller := str(uuid4()), cwd=isolated_home)
    monkeypatch.setenv("CODEX_THREAD_ID", caller)
    closed = []
    desktop.close = lambda session, closing: closed.append(session.name) or True  # type: ignore[attr-defined]
    commands = {line[0]: line for line in _skill_commands("sessions")}

    assert main(commands["ps"]) == 0
    [entry] = [
        e
        for e in json.loads(capsys.readouterr().out)
        if e["kind"] == agent and e["repo"] == str(machine.repo)
    ]
    values = {"SESSION_ID": entry["session_id"], "PID": str(entry["pid"])}
    for command in ("focus-id", "close"):
        assert main([values.get(word, word) for word in commands[command]]) == 0
    name = "mine" if agent == "claude" else "api"
    assert (desktop.visited, closed) == ([name], [name])


def test_the_codex_skills_run_command_lines_of_the_cli() -> None:
    commands = _skill_commands("sessions") + _skill_commands("tab")
    assert [line[0] for line in commands] == [
        "ps",
        "focus-id",
        "focus",
        "next",
        "close",
        "open-tab",
    ]
    for line in commands:
        words = ["42" if word == "PID" else word for word in line]
        build_parser().parse_args(words)
