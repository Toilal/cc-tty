from __future__ import annotations

import io
import json
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest

from cc_tty import attention, codex, delegate, procs, registry, sessions, terminals
from cc_tty.cli import main
from cc_tty.commands import doctor
from cc_tty.waiting import roster
from tests.test_delegate import _write_live_session


@pytest.fixture
def tui(monkeypatch, isolated_home):
    repo = isolated_home / "api"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.setenv("CODEX_HOME", str(isolated_home / ".codex"))
    monkeypatch.setenv("TERM_PROGRAM", "ghostty")
    monkeypatch.setenv("GHOSTTY_SURFACE_ID", "bc00")
    table = {
        321: procs.ProcInfo(123, "codex", "started"),
        123: procs.ProcInfo(1, "ghostty", "earlier"),
    }
    monkeypatch.setattr(procs.os, "getppid", lambda: 321)
    info = procs.info
    monkeypatch.setattr(procs, "info", lambda pid: table.get(pid) or info(pid))
    monkeypatch.setattr(procs, "_codex_args", lambda pid: ["--no-daemon", "--", "exec"])
    return table


def hook(monkeypatch, thread, event="SessionStart", **fields):
    payload = dict(
        session_id=thread,
        hook_event_name=event,
        cwd=str(codex.home().parent / "api"),
        transcript_path="/private/rollout.jsonl",
        prompt="secret",
        **fields,
    )
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert main(["hook", "codex"]) == 0


def test_codex_ps_focus_and_privacy(tui, monkeypatch, capsys):
    thread = str(uuid4())
    hook(monkeypatch, thread, source="startup")
    assert main(["ps", "--json"]) == 0
    [entry] = json.loads(capsys.readouterr().out)
    assert (entry["kind"], entry["session_id"], entry["pid"], entry["name"]) == (
        "codex",
        "codex_" + thread,
        321,
        "api",
    )
    record = registry.get(entry["session_id"])
    assert (record.terminal_pid, record.proc_start, record.config_dir) == (
        123,
        "started",
        str(codex.home()),
    )
    assert "secret" not in repr(record)
    targets = []
    monkeypatch.setattr(
        terminals,
        "backend",
        lambda: SimpleNamespace(focus=lambda s: targets.append(s.terminal_id) or True),
    )
    assert main(["focus", "api"]) == 0
    assert targets == ["bc00"]
    assert main(["ps"]) == 0
    assert "api" in capsys.readouterr().out


def test_repeat_resume_switch_and_late_end(tui, monkeypatch):
    first, second = str(uuid4()), str(uuid4())
    hook(monkeypatch, first)
    [original] = sessions.live()
    hook(monkeypatch, first, source="compact")
    assert sessions.live() == [original]
    hook(monkeypatch, second, source="resume")
    hook(monkeypatch, first, "SessionEnd", reason="other")
    assert registry.get(original.session_id).end_reason == "resume"
    assert [s.session_id for s in sessions.live()] == ["codex_" + second]
    hook(monkeypatch, second, "SessionEnd", reason="other")
    assert sessions.live() == []
    assert registry.get("codex_" + second).end_reason == registry.CLOSED


@pytest.mark.parametrize(
    "args",
    [["exec"], ["--no-daemon", "exec"], ["app-server"], ["--no-daemon", "e"], []],
)
def test_noninteractive_process_is_ignored(tui, monkeypatch, args):
    monkeypatch.setattr(procs, "_codex_args", lambda pid: args)
    hook(monkeypatch, str(uuid4()))
    assert registry.all_records() == []


def test_non_session_events_and_dead_tui(tui, monkeypatch):
    hook(monkeypatch, str(uuid4()), "SubagentStart")
    hook(monkeypatch, str(uuid4()), agent_id="child")
    hook(monkeypatch, "bad id")
    assert sessions.live() == []
    hook(monkeypatch, str(uuid4()))
    assert len(sessions.live()) == 1
    tui[321] = procs.ProcInfo(1, "codex", "reused")
    assert sessions.live() == []


def test_same_repository_and_native_id(tui, monkeypatch, isolated_home):
    repo = isolated_home / "api"
    thread = str(uuid4())
    _write_live_session(isolated_home / ".claude", thread, repo, "api")
    hook(monkeypatch, thread)
    assert [s.agent for s in sessions.find(thread)] == ["claude"]
    assert [s.agent for s in sessions.find("codex_" + thread)] == ["codex"]
    route = delegate.route(str(repo))
    assert [s.agent for s in route.sessions] == ["claude"]
    assert route.codex_open


def test_unreadable_event_does_not_replace_a_live_thread(tui, monkeypatch):
    thread = str(uuid4())
    hook(monkeypatch, thread)
    hook(monkeypatch, str(uuid4()), source={"prompt": "secret"})
    assert [r.session_id for r in codex.live()] == ["codex_" + thread]


def test_doctor_checks_both_commands(tui, monkeypatch):
    monkeypatch.setattr(doctor.shutil, "which", lambda _: "codex")
    assert doctor._codex()[0].status == doctor.WARN
    codex.home().mkdir(exist_ok=True)
    hooks = {}
    for event, status in (("SessionStart", doctor.WARN), ("SessionEnd", doctor.OK)):
        hooks[event] = [
            {"hooks": [{"type": "command", "command": "cc-tty hook codex"}]}
        ]
        (codex.home() / "hooks.json").write_text(json.dumps({"hooks": hooks}))
        assert doctor._codex()[0].status == status


@pytest.mark.parametrize("options", [[], ["--keep-shell"]])
def test_codex_cannot_close_its_own_tab(tui, monkeypatch, options):
    thread = str(uuid4())
    hook(monkeypatch, thread)
    monkeypatch.setattr(
        terminals, "backend", lambda: pytest.fail("closed own terminal")
    )
    monkeypatch.setattr("os.kill", lambda *a: pytest.fail("signalled self"))
    assert main(["close", "codex_" + thread, *options]) == 1
    assert len(sessions.live()) == 1


def test_codex_name_is_not_a_terminal_title(tui, monkeypatch):
    from cc_tty.terminals.ghostty import macos

    hook(monkeypatch, str(uuid4()))
    [session] = sessions.live()
    monkeypatch.setattr(procs, "tty_of", lambda pid: None)
    other = macos.Terminal("1", session.name, "/other")
    real = macos.Terminal("2", "some task", session.cwd)
    assert macos.find_terminal([other], session) is None
    assert macos.find_terminal([other, real], session) is None
    assert macos.find_terminal([other, real, real], session) is None


@pytest.mark.parametrize(
    "args",
    [
        ["-C", "review"],
        ["please review this"],
        ["-m", "exec", "resume"],
        ["--", "exec"],
    ],
)
def test_interactive_arguments_may_name_commands(tui, monkeypatch, args):
    monkeypatch.setattr(procs, "_codex_args", lambda pid: ["--no-daemon", *args])
    hook(monkeypatch, str(uuid4()))
    assert len(sessions.live()) == 1


def test_doctor_rejects_filtered_registration(tui):
    codex.home().mkdir(exist_ok=True)
    hook = {"type": "command", "command": "cc-tty hook codex"}
    events = {
        "SessionStart": [{"matcher": "resume", "hooks": [hook]}],
        "SessionEnd": [{"hooks": [hook]}],
    }
    (codex.home() / "hooks.json").write_text(json.dumps({"hooks": events}))
    assert doctor._codex()[0].status == doctor.WARN


def test_doctor_keeps_claude_options_and_ignores_codex_for_the_mod(tui, monkeypatch):
    registry.SessionRecord(
        "claude-id", "/repo", started_at=2, plugin_options={"auto_switch": "on"}
    ).save()
    hook(monkeypatch, str(uuid4()))
    for check in ("_linux", "_macos", "_claude"):
        monkeypatch.setattr(doctor, check, list)
    monkeypatch.setattr(doctor.idle, "seconds", lambda: None)
    monkeypatch.setattr(doctor.watcher, "is_watching", lambda: False)
    monkeypatch.setattr(doctor, "_cli", lambda: doctor.Check("ok", "cli"))
    checks = {c.label: c.status for c in doctor.checks()}
    assert (checks["mod"], checks["watcher"], checks["idle time"]) == (
        "ok",
        "ok",
        "warn",
    )


def test_ps_hides_only_the_launcher_of_a_live_codex(tui, monkeypatch, capsys):
    from cc_tty import runs

    thread = str(uuid4())
    tui[321] = procs.ProcInfo(210, "codex", "started")
    for pid in (210, 211):
        tui[pid] = procs.ProcInfo(123, "launcher", "earlier")
        run = runs.create("command", "/repo", "codex --no-daemon", name=f"task{pid}")
        run.pid = pid
        run.terminal_id = "bc00"
        run.save()
        if pid == 210:
            monkeypatch.setenv(runs.RUN_ID_ENV, run.run_id)
    hook(monkeypatch, thread)
    assert main(["ps", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [row["kind"] for row in rows] == ["codex", "command"]
    assert rows[-1]["pid"] == 211
    hook(monkeypatch, thread, "SessionEnd")
    assert main(["ps", "--json"]) == 0
    assert {row["pid"] for row in json.loads(capsys.readouterr().out)} == {210, 211}


def test_launched_codex_keeps_tab_name_and_thread(tui, monkeypatch):
    from cc_tty import runs

    thread = str(uuid4())
    tui[321] = procs.ProcInfo(210, "codex", "started")
    tui[210] = procs.ProcInfo(123, "launcher", "earlier")
    run = runs.create(
        "codex", "/repo", "codex --no-daemon", name="chosen", prompt="task"
    )
    run.pid = 210
    run.terminal_id = "bc00"
    run.save()
    monkeypatch.setenv(runs.RUN_ID_ENV, run.run_id)
    monkeypatch.setattr(
        procs,
        "environ_var",
        lambda pid, key: run.run_id if key == runs.RUN_ID_ENV else None,
    )
    hook(monkeypatch, thread)
    assert run.reload().session_id == "codex_" + thread
    assert run.reload().prompt is None
    assert sessions.find("chosen") == sessions.live()
    assert sessions.find("chosen")[0].session_id == "codex_" + thread


@pytest.mark.parametrize("tty", ["/dev/ttys012", None])
def test_codex_macos_tty(tui, monkeypatch, tty):
    from cc_tty.terminals.ghostty import macos

    hook(monkeypatch, str(uuid4()))
    [session] = sessions.live()
    backend = macos.MacOSBackend()
    other = macos.Terminal("1", "other", session.cwd)
    real = macos.Terminal("2", "task", "/shell")
    monkeypatch.setattr(backend, "terminals", lambda: [other, real])
    monkeypatch.setattr(procs, "tty_of", lambda pid: tty)
    calls = []

    def apple(script, *args):
        if script == macos.LIST_TERMINAL_TTYS:
            return "1\t/dev/ttys011\n2\t/dev/ttys012"
        calls.append(args)
        return "ok"

    monkeypatch.setattr(macos, "osascript", apple)
    assert backend.focus(session) == bool(tty)
    assert backend.close(session, lambda: None) == bool(tty)
    assert calls == ([("focus", "2"), ("close", "2")] if tty else [])


@pytest.mark.parametrize("listing", ["", "1\t/dev/a\n2\t/dev/a", "1\t/dev/b"])
def test_missing_or_ambiguous_macos_device(tui, monkeypatch, listing):
    from cc_tty.terminals.ghostty import macos

    hook(monkeypatch, str(uuid4()))
    [session] = sessions.live()
    monkeypatch.setattr(procs, "tty_of", lambda pid: "/dev/a")
    monkeypatch.setattr(macos, "osascript", lambda script: listing)
    assert not macos.MacOSBackend().focus(session)


def test_codex_mixed_tabs_and_pid_reuse(tui, monkeypatch):
    from dataclasses import replace

    from cc_tty.terminals.ghostty import macos

    hook(monkeypatch, str(uuid4()))
    [session] = sessions.live()
    backend = macos.MacOSBackend()
    other = replace(session, pid=234, agent="claude", session_id="other")
    monkeypatch.setattr(procs, "tty_of", lambda pid: f"/dev/{pid}")
    monkeypatch.setattr(macos, "osascript", lambda script: "1\t/dev/234\n2\t/dev/321")
    assert backend._target(other).id == "1"
    assert backend._target(session).id == "2"
    tui[321] = procs.ProcInfo(1, "other", "reused")
    assert backend._target(session) is None


@pytest.mark.parametrize(
    ("starts", "end", "result"),
    [
        ([".*"], "^other$", doctor.OK),
        (["*"], "", doctor.OK),
        ([""], "*", doctor.OK),
        (["a{,2}"], "other", doctor.WARN),
        (["[a&&z]|^(resume|fork|compact|clear)$"], "other", doctor.WARN),
        (["(", "startup|resume|clear|compact|fork"], "other", doctor.OK),
        (["start|sum"], "other", doctor.WARN),
        (["(?=startup|resume)"], "other", doctor.WARN),
        (["a{4294967296}"], "other", doctor.WARN),
        ([], "other", doctor.WARN),
        (["^startup$", "^resume$", "clear|compact|fork"], "^other$", doctor.OK),
        (["startup|resume"], "^other$", doctor.WARN),
        ([".*"], "never", doctor.WARN),
        (["("], "other", doctor.WARN),
        (["^startup$"], ".*", doctor.WARN),
    ],
)
def test_hook_matchers(tui, starts, end, result):
    codex.home().mkdir(exist_ok=True)
    hook = {"type": "command", "command": "cc-tty hook codex"}
    events = {
        "SessionStart": [{"matcher": pattern, "hooks": [hook]} for pattern in starts],
        "SessionEnd": [{"matcher": end, "hooks": [hook]}],
    }
    (codex.home() / "hooks.json").write_text(json.dumps({"hooks": events}))
    assert doctor._codex()[0].status == result


REAL_ARGS = procs._codex_args


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["--no-daemon", "review this change"], True),
        (["--no-daemon", "review", "change"], False),
        (["--no-daemon", "exec", "change"], False),
        (["--no-daemon", "-C", "repo path", "exec", "change"], False),
        (["--no-daemon", "-C", "review", "--", "task"], True),
        ([], False),
    ],
)
def test_macos_codex_argv(tui, monkeypatch, argv, expected):
    import struct

    monkeypatch.setattr(procs, "_codex_args", REAL_ARGS)

    args = ["/path with spaces/codex", *argv]
    raw = (
        struct.pack("i", len(args))
        + b"/codex\0\0"
        + b"\0".join(a.encode() for a in args)
        + b"\0OTHER=--no-daemon\0"
        if argv
        else b""
    )
    monkeypatch.setattr(procs, "LINUX", False)
    monkeypatch.setattr(procs, "_ps_command", lambda pid: " ".join(["codex", *argv]))
    monkeypatch.setattr(procs, "_darwin_procargs", lambda pid: raw, raising=False)
    assert bool(procs.codex_tui()) == expected


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["review this change", "--no-daemon"], True),
        (["resume", "--no-daemon"], True),
        (["fork", "--no-daemon"], True),
        (["--no-daemon", "-i", "first.png", "review", "--", "check this"], True),
        (["--no-daemon", "please", "review", "this"], False),
        (["--no-daemon", "please", "exec"], False),
        (["--no-daemon", "doctor"], False),
        (["-c", "model=x"], True),
        (["--profile", "lab", "resume"], True),
        (["--profile", "lab", "exec", "task"], False),
        (["--no-daemon", "--remote", "unix://"], True),
        (["--remote", "unix://", "-c", "model=x"], False),
        (["app-server", "--listen", "unix://"], False),
    ],
)
def test_codex_global_options(args, expected):
    assert procs._interactive_codex(args) == expected


@pytest.mark.parametrize("event", ["old-end", "new-end", "reused", "switch"])
def test_resume_keeps_another_live_owner(tui, monkeypatch, event):
    thread = str(uuid4())
    hook(monkeypatch, thread)
    tui[322] = procs.ProcInfo(123, "codex", "new")
    monkeypatch.setattr(procs.os, "getppid", lambda: 322)
    monkeypatch.setenv("GHOSTTY_SURFACE_ID", "bc01")
    hook(monkeypatch, thread, source="resume")
    assert [s.pid for s in sessions.live()] == [322]
    if event == "reused":
        tui[322] = procs.ProcInfo(123, "codex", "reused")
    elif event == "switch":
        hook(monkeypatch, str(uuid4()), source="resume")
    else:
        if event == "old-end":
            monkeypatch.setattr(procs.os, "getppid", lambda: 321)
        hook(monkeypatch, thread, "SessionEnd", reason="other")
    [owner] = sessions.find("codex_" + thread)
    assert (owner.pid, owner.terminal_id) == (
        (322, "bc01") if event == "old-end" else (321, "bc00")
    )
    if event != "reused":
        assert registry.get(owner.session_id).claude_pid == owner.pid


@pytest.mark.parametrize("missing", ["startup", "resume", "fork", "clear", "compact"])
def test_any_missing_start_source(tui, missing):
    starts = {"startup", "resume", "fork", "clear", "compact"}
    test_hook_matchers(
        tui, ["|".join(sorted(starts - {missing}))], "other", doctor.WARN
    )


@pytest.mark.parametrize("extra", [{"command": "unrelated"}, {"timeout": "bad"}])
def test_doctor_checks_the_actual_matching_handler(tui, extra):
    codex.home().mkdir(exist_ok=True)
    hook = {"type": "command", "command": "cc-tty hook codex"}
    events = {
        "SessionStart": [
            {"hooks": [{**hook, **extra}]},
            {"matcher": "resume", "hooks": [hook]},
        ],
        "SessionEnd": [{"hooks": [hook]}],
    }
    (codex.home() / "hooks.json").write_text(json.dumps({"hooks": events}))
    assert doctor._codex()[0].status == doctor.WARN


def test_older_ghostty_keeps_claude_controls(tui, monkeypatch):
    from dataclasses import replace

    from cc_tty.terminals.ghostty import macos

    hook(monkeypatch, str(uuid4()))
    [session] = sessions.live()
    other = replace(session, pid=234, agent="claude", name="api", session_id="other")
    backend = macos.MacOSBackend()
    monkeypatch.setattr(procs, "tty_of", lambda pid: f"/dev/{pid}")
    monkeypatch.setattr(
        backend, "terminals", lambda: [macos.Terminal("1", "api", session.cwd)]
    )

    def apple(script, *args):
        if script == macos.LIST_TERMINAL_TTYS:
            raise macos.Error("unsupported property")
        if script == macos.VERSION:
            return "1.3.2"
        assert args[1] == "1"
        return "ok"

    monkeypatch.setattr(macos, "osascript", apple)
    assert backend.focus(other)
    assert not backend.close(other, lambda: pytest.fail("guessed a terminal"))
    assert not backend.focus(session)


def test_close_preserves_the_surviving_launcher(tui, monkeypatch):
    from cc_tty import runs
    from tests.test_commands import FakeBackend

    monkeypatch.setattr(terminals, "backend", FakeBackend)

    thread = str(uuid4())
    launchers = {}
    for pid in (321, 322):
        tui[pid] = procs.ProcInfo(pid - 100, "codex", "started")
        tui[pid - 100] = procs.ProcInfo(123, "launcher", "earlier")
        run = runs.create("codex", "/repo", "codex --no-daemon", name=f"task{pid}")
        run.pid = pid - 100
        run.terminal_id = str(pid)
        run.save()
        launchers[pid] = run
        monkeypatch.setattr(procs.os, "getppid", lambda p=pid: p)
        monkeypatch.setenv("GHOSTTY_SURFACE_ID", run.terminal_id)
        monkeypatch.setenv(runs.RUN_ID_ENV, run.run_id)
        hook(monkeypatch, thread, source="resume")
    monkeypatch.setattr(
        procs,
        "environ_var",
        lambda pid, key: launchers[pid].run_id if key == runs.RUN_ID_ENV else None,
    )
    monkeypatch.setattr(procs.os, "getppid", lambda: 1)
    assert main(["close", "codex_" + thread]) == 0
    assert launchers[321].reload().running
    assert not launchers[322].reload().running
    tui[322] = procs.ProcInfo(1, "gone", "reused")
    assert sessions.find("task321")[0].pid == 321


@pytest.mark.parametrize("version", ["1.4.0", "", "1.30.0"])
def test_failed_device_query_never_closes_by_title(tui, monkeypatch, version):
    from dataclasses import replace

    from cc_tty.terminals.ghostty import macos

    hook(monkeypatch, str(uuid4()))
    [session] = sessions.live()
    other = replace(session, pid=234, agent="claude", name="api", session_id="other")
    backend = macos.MacOSBackend()
    monkeypatch.setattr(procs, "tty_of", lambda pid: f"/dev/{pid}")
    monkeypatch.setattr(
        backend,
        "terminals",
        lambda: [
            macos.Terminal("1", "api", session.cwd),
            macos.Terminal("2", "changed", session.cwd),
        ],
    )

    def apple(script, *args):
        if script == macos.LIST_TERMINAL_TTYS:
            raise macos.Error("AppleScript error -1728")
        if script == getattr(macos, "VERSION", None):
            return version
        pytest.fail("acted on the wrong terminal")

    monkeypatch.setattr(macos, "osascript", apple)
    assert not backend.focus(other)
    with pytest.raises(macos.Error, match="1728"):
        backend.close(other, lambda: pytest.fail("marked the wrong session"))


@pytest.mark.parametrize(
    ("extra", "result"),
    [
        ({}, doctor.OK),
        ({"timeout": None}, doctor.OK),
        ({"timeout": 10}, doctor.OK),
        ({"timeout": True}, doctor.WARN),
        ({"timeout": -1}, doctor.WARN),
        ({"timeout": 2**64}, doctor.WARN),
        ({"timeout": "bad"}, doctor.WARN),
    ],
)
def test_doctor_optional_timeout(tui, extra, result):
    codex.home().mkdir(exist_ok=True)
    hook = {"type": "command", "command": "cc-tty hook codex"}
    events = {event: [{"hooks": [hook]}] for event in ("SessionStart", "SessionEnd")}
    events["PostToolUse"] = [
        {"hooks": [{"type": "command", "command": "true", **extra}]}
    ]
    (codex.home() / "hooks.json").write_text(json.dumps({"hooks": events}))
    assert doctor._codex()[0].status == result


def test_activity_is_scoped_to_the_current_codex_turn(tui, monkeypatch, capsys):
    thread = str(uuid4())
    key = "codex_" + thread
    unrelated = attention.record(thread, attention.WAITING)
    hook(monkeypatch, thread)
    hook(monkeypatch, thread, "UserPromptSubmit", turn_id="first")
    assert main(["ps", "--json"]) == 0
    [entry] = json.loads(capsys.readouterr().out)
    assert entry["state"] == "working"
    assert attention.recorded(thread) == unrelated
    assert attention.recorded(key).auto_switch == "off"
    attention.set_options(key, "questions", 7)
    hook(monkeypatch, thread, "PermissionRequest", turn_id="first")
    hook(monkeypatch, thread, "UserPromptSubmit", turn_id="second")
    hook(monkeypatch, thread, "PermissionRequest", turn_id="first")
    hook(monkeypatch, thread, "Stop", turn_id="first")
    item = attention.recorded(key)
    assert (item.state, item.auto_switch, item.delay) == ("working", "questions", 7)
    assert "secret" not in repr(item.other)


def test_next_visits_codex_permission_before_completed_claude(tui, monkeypatch, capsys):
    thread = str(uuid4())
    key = "codex_" + thread
    hook(monkeypatch, thread)
    hook(monkeypatch, thread, "UserPromptSubmit", turn_id="turn")
    hook(monkeypatch, thread, "PermissionRequest", turn_id="turn")
    assert capsys.readouterr().out == ""
    [tab] = sessions.live()
    claude = replace(tab, session_id=thread, pid=777, name="web", agent="claude")
    attention.record(thread, attention.DONE)
    monkeypatch.setattr(sessions, "live", lambda: [claude, tab])
    monkeypatch.setattr(procs.os, "getppid", lambda: 1)
    targets = []
    monkeypatch.setattr(
        terminals,
        "backend",
        lambda: SimpleNamespace(focus=lambda s: targets.append(s.session_id) or True),
    )
    assert main(["waiting"]) == 0
    assert "  api: approval requested" in capsys.readouterr().out
    roster.write_roster(roster.roster(sessions.live(), attention.all_recorded()))
    assert json.loads(roster.roster_path().read_text())[0]["name"] == "api"
    assert main(["next"]) == 0
    assert targets == [key]
    monkeypatch.setattr(procs.os, "getppid", lambda: 321)
    assert attention.recorded(key).served
    assert main(["next"]) == 0
    assert targets == [key, thread]


@pytest.mark.parametrize(
    ("event", "expected"),
    [
        ("PostToolUse", "working"),
        ("Interrupt", ""),
        ("UserPromptSubmit", "working"),
        ("Stop", "done"),
        ("SessionEnd", None),
        ("die", None),
    ],
)
def test_codex_permission_clears(tui, monkeypatch, event, expected):
    thread = str(uuid4())
    key = "codex_" + thread
    hook(monkeypatch, thread)
    hook(monkeypatch, thread, "PermissionRequest", turn_id="one")
    assert attention.recorded(key).state == "waiting"
    if event == "die":
        tui.pop(321)
    else:
        hook(
            monkeypatch,
            thread,
            event,
            turn_id="two" if event == "UserPromptSubmit" else "one",
        )
    item = attention.recorded(key)
    assert (item.state if item else None) == expected
    queued = roster.queue(sessions.live(), attention.all_recorded())
    assert [entry.state for entry in queued] == (["done"] if event == "Stop" else [])


def test_ambiguous_events_cannot_queue_or_start_switches(tui, monkeypatch):
    thread = str(uuid4())
    hook(monkeypatch, thread)
    starts = []
    monkeypatch.setattr(
        "cc_tty.waiting.watcher.ensure_watching", lambda: starts.append(True)
    )
    hook(monkeypatch, thread, "Notification", turn_id="turn")
    hook(monkeypatch, thread, "PermissionRequest")
    hook(monkeypatch, thread, "PermissionRequest", turn_id="turn", agent_id="child")
    hook(monkeypatch, str(uuid4()), "PermissionRequest", turn_id="turn")
    assert attention.all_recorded() == {}
    assert starts == []
    hook(monkeypatch, thread, "PermissionRequest", turn_id="turn")
    assert starts == [True]


@pytest.mark.parametrize(
    ("event", "turn", "expected"),
    [
        ("PermissionRequest", "one", "waiting"),
        ("PostToolUse", "one", "working"),
        ("Interrupt", "one", ""),
        ("Stop", "one", "done"),
        ("PermissionRequest", "old", "done"),
        ("UserPromptSubmit", "two", "working"),
    ],
)
def test_codex_continuation_after_stop(tui, monkeypatch, event, turn, expected):
    thread = str(uuid4())
    key = "codex_" + thread
    hook(monkeypatch, thread)
    hook(monkeypatch, thread, "UserPromptSubmit", turn_id="one")
    hook(monkeypatch, thread, "Stop", turn_id="one")
    attention.mark_served(key)
    hook(monkeypatch, thread, event, turn_id=turn)
    item = attention.recorded(key)
    assert item.state == expected
    if expected == "done":
        assert item.served


@pytest.mark.parametrize(
    ("visited", "second"), [(True, "pwd"), (True, "ls"), (False, "ls")]
)
def test_codex_repeated_approval(tui, monkeypatch, visited, second):
    thread = str(uuid4())
    key = "codex_" + thread
    hook(monkeypatch, thread)
    hook(
        monkeypatch,
        thread,
        "PermissionRequest",
        turn_id="one",
        tool_name="Bash",
        tool_input={"command": "pwd"},
    )
    first = attention.recorded(key)
    if visited:
        attention.mark_served(key)
    hook(
        monkeypatch,
        thread,
        "PermissionRequest",
        turn_id="one",
        tool_name="Bash",
        tool_input={"command": second},
    )
    item = attention.recorded(key)
    assert not item.served
    assert (item.at == first.at) is (not visited)
    assert "command" not in repr(item.other)


@pytest.mark.parametrize("event", ["end", "switch", "die", "progress", "hidden-end"])
def test_codex_activity_follows_live_owner(tui, monkeypatch, event):
    thread = str(uuid4())
    key = "codex_" + thread
    hook(monkeypatch, thread)
    hook(monkeypatch, thread, "PermissionRequest", turn_id="one")
    original = attention.recorded(key)
    tui[322] = procs.ProcInfo(123, "codex", "new")
    monkeypatch.setattr(procs.os, "getppid", lambda: 322)
    hook(monkeypatch, thread, source="resume")
    assert attention.recorded(key) is None
    hook(monkeypatch, thread, "UserPromptSubmit", turn_id="two")
    latest = attention.recorded(key)
    assert latest.state == "working"
    if event in {"progress", "hidden-end"}:
        monkeypatch.setattr(procs.os, "getppid", lambda: 321)
        hook(
            monkeypatch,
            thread,
            "SessionEnd" if event == "hidden-end" else "PostToolUse",
            turn_id="one",
        )
        assert attention.recorded(key) == latest
        if event == "hidden-end":
            return
        monkeypatch.setattr(procs.os, "getppid", lambda: 322)
    if event == "die":
        tui.pop(322)
    elif event == "switch":
        hook(monkeypatch, str(uuid4()), source="resume")
    else:
        hook(monkeypatch, thread, "SessionEnd")
    active = attention.recorded(key)
    assert active is not None
    assert attention.all_recorded()[key] == active
    if event == "progress":
        assert active.state == "working"
        assert active.other["turn_id"] == "one"
    else:
        assert active == original
        assert [
            e.session.pid
            for e in roster.queue(sessions.live(), attention.all_recorded())
        ] == [321]


def test_watcher_refreshes_the_selected_codex_owner(tui, monkeypatch):
    from cc_tty.waiting import watcher

    thread = str(uuid4())
    hook(monkeypatch, thread)
    watching = watcher.Watcher(SimpleNamespace(focused_title=lambda: None))
    assert watching.live(100)[0].pid == 321
    tui[322] = procs.ProcInfo(123, "codex", "new")
    monkeypatch.setattr(procs.os, "getppid", lambda: 322)
    hook(monkeypatch, thread, source="resume")
    hook(monkeypatch, thread, "PermissionRequest", turn_id="two")
    assert watching.observe(101).waiting[0].session.pid == 322


def test_next_does_not_visit_a_stale_owner(tui, monkeypatch):
    thread = str(uuid4())
    key = "codex_" + thread
    hook(monkeypatch, thread)
    stale = sessions.live()
    tui[322] = procs.ProcInfo(123, "codex", "new")
    monkeypatch.setattr(procs.os, "getppid", lambda: 322)
    hook(monkeypatch, thread, source="resume")
    hook(monkeypatch, thread, "PermissionRequest", turn_id="turn")
    monkeypatch.setattr(procs.os, "getppid", lambda: 1)
    monkeypatch.setattr(sessions, "live", lambda: stale)
    targets = []
    monkeypatch.setattr(
        terminals,
        "backend",
        lambda: SimpleNamespace(focus=lambda s: targets.append(s.pid) or True),
    )
    assert main(["next"]) == 0
    assert not targets
    assert not attention.recorded(key).served


def test_next_visit_does_not_consume_a_replacement_owner(tui, monkeypatch):
    thread = str(uuid4())
    key = "codex_" + thread
    hook(monkeypatch, thread)
    hook(monkeypatch, thread, "PermissionRequest", turn_id="one")
    monkeypatch.setattr(procs.os, "getppid", lambda: 1)

    def visit(tab):
        assert tab.pid == 321
        tui[322] = procs.ProcInfo(123, "codex", "new")
        monkeypatch.setattr(procs.os, "getppid", lambda: 322)
        hook(monkeypatch, thread, source="resume")
        hook(monkeypatch, thread, "PermissionRequest", turn_id="two")
        return True

    monkeypatch.setattr(terminals, "backend", lambda: SimpleNamespace(focus=visit))
    assert main(["next"]) == 0
    assert not attention.recorded(key).served
