from __future__ import annotations

import json
import os
from contextlib import nullcontext
from types import SimpleNamespace
from uuid import uuid4

import pytest

from cc_tty import (
    agents,
    attention,
    bindings,
    codex,
    marker,
    procs,
    sessions,
    state,
    terminals,
)
from cc_tty.cli import main
from cc_tty.commands import statusline
from cc_tty.terminals.ghostty import linux, macos
from cc_tty.waiting import roster, watcher


@pytest.fixture
def clients(monkeypatch, isolated_home):
    repo = isolated_home / "project"
    (repo / ".git").mkdir(parents=True)
    env = {}
    table = {777: procs.ProcInfo(1, "codex", "server")}
    now = [100.0]
    devices = {}
    overrides = {}
    for pid in (111, 222):
        table[pid] = procs.ProcInfo(101, "codex", f"start-{pid}")
        devices[pid] = f"/dev/ttys{pid}"
        token = uuid4().hex
        overrides[pid] = marker.override(token)
        env[pid] = {
            "CC_TTY_CLIENT": token,
            "TERM_PROGRAM": "ghostty",
            "GHOSTTY_SURFACE_ID": str(pid),
        }
        state.write_json(
            bindings.path(token),
            {
                "root": pid,
                "start": table[pid].start,
                "surface": str(pid),
                "terminal": "ghostty",
                "tty": devices[pid],
                "at": now[0],
            },
        )
    monkeypatch.setattr(bindings, "clock", lambda: now[0])
    monkeypatch.setattr(procs, "info", table.get)
    # Use the fake process table on both platforms.
    monkeypatch.setattr(procs, "sys", SimpleNamespace(platform="linux"))

    # Use an actual file descriptor and model its kernel snapshot.
    proc = isolated_home / "proc"
    for pid in (111, 222):
        (proc / str(pid)).mkdir(parents=True)
        (proc / str(pid) / "stat").write_text(str(pid))

    def image(fd):
        pid = int(os.pread(fd, 16, 0))
        return table.get(pid), overrides[pid]

    monkeypatch.setattr(procs, "PROC", proc)
    monkeypatch.setattr(procs, "_linux_image", image)
    monkeypatch.setattr(procs, "tty_of", devices.get)
    monkeypatch.setattr(procs, "environ_var", lambda pid, k: env[pid].get(k))
    monkeypatch.setattr(procs, "codex_server", lambda: "777:server")
    monkeypatch.setattr(procs, "codex_tui", lambda: None)
    monkeypatch.setattr(procs, "find_claude_pid", lambda: None)
    monkeypatch.setattr(
        procs,
        "_codex_args",
        lambda pid: ["--remote", "unix://", "-c", overrides[pid]],
    )
    monkeypatch.setattr(procs, "LINUX", False)
    monkeypatch.setattr(procs, "_ps", lambda *a: "S+")
    monkeypatch.setattr(watcher, "ensure_watching", lambda: None)
    active = {}

    def read(pid, key):
        now[0] += 0.01
        active[pid] = key
        snapshot = {
            "config": {"statusline_items": json.loads(overrides[pid].split("=", 1)[1])},
            "thread": {"id": key, "workspace": {"cwd": str(repo)}},
        }
        return statusline.respond(
            "resources/read",
            {
                "uri": statusline.URI,
                "_meta": {"com.openai/codex-statusline-state": snapshot},
            },
        )

    def refresh(_):
        now[0] += 0.1
        for pid, key in active.items():
            read(pid, key)

    monkeypatch.setattr(
        bindings, "time", SimpleNamespace(sleep=refresh, time=lambda: 50)
    )
    targets = []
    backend = linux.LinuxBackend()
    monkeypatch.setattr(watcher.idle, "watch_input", lambda: nullcontext(lambda: False))
    monkeypatch.setattr(linux, "terminal_pid", lambda: 42)
    monkeypatch.setattr(
        linux.a11y, "watch_focus", lambda pid: nullcontext(lambda: False)
    )
    monkeypatch.setattr(linux.dbus, "call_uint", lambda *_: 40000)
    monkeypatch.setattr(backend, "present_surface", targets.append)
    monkeypatch.setattr(terminals, "backend", lambda: backend)
    return SimpleNamespace(
        read=read,
        targets=targets,
        now=now,
        table=table,
        env=env,
        active=active,
        devices=devices,
        overrides=overrides,
    )


def test_same_repo_and_title(clients, monkeypatch, capsys):
    a, b = str(uuid4()), str(uuid4())
    clients.read(111, a)
    clients.read(222, b)
    assert main(["focus", "project"]) == 0
    assert main(["focus", "project2"]) == 0
    assert clients.targets == ["111", "222"]
    ended = []
    with monkeypatch.context() as patch:
        patch.setattr(os, "kill", lambda pid, _: ended.append(pid))
        assert main(["close", "codex_" + a]) == 0
    assert ended[-1] == 111
    assert "goes on in Codex's daemon" in capsys.readouterr().err
    assert main(["ps", "--json"]) == 0
    output = capsys.readouterr().out
    assert len(json.loads(output)) == 2
    assert all(value["CC_TTY_CLIENT"] not in output for value in clients.env.values())

    def apple(script, *args):
        if script == macos.LIST_TERMINAL_TTYS:
            return "a\t/dev/ttys111\nb\t/dev/ttys222"
        clients.targets.append(args)
        return "ok"

    monkeypatch.setattr(macos, "osascript", apple)
    monkeypatch.setattr(terminals, "backend", macos.MacOSBackend)
    assert main(["focus", "codex_" + b]) == 0
    assert clients.targets[-1] == ("focus", "b")


def test_resume_during_focus(clients):
    a, b = str(uuid4()), str(uuid4())
    clients.read(111, a)
    [old] = sessions.live()
    clients.active[111] = b
    assert not terminals.backend().focus(old)
    assert not sessions.find("codex_" + a)
    assert main(["focus", "codex_" + b]) == 0
    assert clients.targets == ["111"]


@pytest.mark.parametrize(
    "reason",
    [
        "closed",
        "reused",
        "daemon",
        "device",
        "surface",
        "client",
        "replacement",
        "background",
        "expired",
        "stalled",
    ],
)
def test_stale_focus(clients, reason, monkeypatch):
    a = str(uuid4())
    clients.read(111, a)
    [old] = sessions.live()
    if reason == "closed":
        del clients.table[111]
    elif reason == "reused":
        clients.table[111] = procs.ProcInfo(101, "codex", "later")
    elif reason == "daemon":
        del clients.table[777]
    elif reason == "device":
        clients.devices[111] = "/dev/ttys002"
    elif reason == "surface":
        clients.env[111]["GHOSTTY_SURFACE_ID"] = "other"
    elif reason == "client":
        clients.env[111]["CC_TTY_CLIENT"] = "other"
    elif reason == "replacement":
        monkeypatch.setattr(procs, "_codex_args", lambda pid: ["app-server"])
    elif reason == "background":
        monkeypatch.setattr(procs, "_ps", lambda *a: "S")
    else:
        clients.active.clear()
        if reason == "expired":
            clients.now[0] += bindings.TTL
    if reason != "stalled":
        assert not sessions.live()
    assert not terminals.backend().focus(old)
    assert not clients.targets


def test_ambiguous_or_unbound(clients, capsys):
    a, b = str(uuid4()), str(uuid4())
    clients.read(111, a)
    [old] = sessions.live()
    clients.read(222, a)
    assert main(["focus", "codex_" + a]) == 1
    assert "no running session" in capsys.readouterr().err
    assert not terminals.backend().focus(old)
    assert not roster.queue(sessions.live(), attention.all_recorded())
    clients.overrides[222] = "tui.status_line=[]"
    footer = clients.read(222, b)["contents"][0]["text"]
    assert "project" in footer
    assert "[Codex]" not in footer
    assert main(["focus", "codex_" + b]) == 1
    assert not clients.targets


def test_manual_and_auto_switch(clients):
    thread = str(uuid4())
    key = "codex_" + thread

    def send(event):
        codex.record({"hook_event_name": event, "session_id": thread, "turn_id": "one"})
        clients.read(111, thread)

    send("UserPromptSubmit")
    send("PermissionRequest")
    [entry] = roster.queue(sessions.live(), attention.all_recorded())
    assert entry.state == "waiting"
    assert main(["next"]) == 0
    assert clients.targets == ["111"]
    assert attention.recorded(key).served
    send("Stop")
    [entry] = roster.queue(sessions.live(), attention.all_recorded())
    assert entry.state == "done"
    assert not watcher._automatic(
        entry, SimpleNamespace(states=attention.all_recorded())
    )
    attention.set_options(key, "all")
    clients.read(111, thread)
    assert watcher._automatic(entry, SimpleNamespace(states=attention.all_recorded()))
    assert terminals.backend().focus(entry.session)


def test_launch(monkeypatch, isolated_home):
    monkeypatch.setenv("GHOSTTY_SURFACE_ID", "abc")
    monkeypatch.setenv("TERM_PROGRAM", "ghostty")
    for name in ("STY", "TMUX", "CODEX_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(procs, "tty_of", lambda pid: "/dev/pts/2")
    monkeypatch.setattr(agents, "executable", lambda agent: "/bin/codex")
    monkeypatch.setattr(procs, "proc_start", lambda pid: "start")
    start = []

    def daemon(cmd, **kw):
        start.append(cmd)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr("cc_tty.commands.codex.subprocess.run", daemon)
    calls = []

    def execute(cmd, args, env=None):
        calls.append((args, env))
        raise SystemExit(0)

    monkeypatch.setattr(os, "execve", execute)
    monkeypatch.setattr(os, "execv", execute)
    monkeypatch.setenv("CODEX_PROFILE", "default")
    cases = (
        ["--profile", "lab", "-c", "model=test"],
        ["--config", "sandbox_mode=read-only"],
        ["--", "-please summarize"],
        ["--", "--no-daemon"],
        ["resume", "--last"],
        ["--sandbox", "read-only", "hello world"],
    )
    for args in cases:
        with pytest.raises(SystemExit):
            main(["codex", *args])
        command, env = calls[-1]
        token = env["CC_TTY_CLIENT"]
        assert command == [
            "/bin/codex",
            "--remote",
            "unix://",
            "-c",
            marker.override(token),
            *args,
        ]
        items = json.loads(command[4].split("=", 1)[1])
        assert marker.decode(items) == token
        assert not marker.decode(items[1:])
        assert not marker.decode([*items[:4], "unknown", *items[5:]])
        assert statusline.left(
            {"config": {"statusline_items": items}}, {"model": {"display_name": "test"}}
        ) == ["test"]
        assert "hello world" not in bindings.path(token).read_text()
    assert len(list(bindings.directory().glob("*.json"))) == len(cases)
    for args in (["--remote", "unix://other"], ["--no-daemon"]):
        with pytest.raises(SystemExit):
            main(["codex", *args])
        assert calls[-1] == (["/bin/codex", *args], None)
    assert start == [["/bin/codex", "app-server", "daemon", "start"]] * len(cases)


@pytest.mark.parametrize(
    "event",
    [
        "none",
        "typing",
        "approval",
        "focus",
        "unknown",
        "paused",
        "disabled",
        "cancel",
        "no_watch",
    ],
)
def test_shared_switch_rechecks(clients, monkeypatch, event):
    from cc_tty.waiting import files

    thread = str(uuid4())
    key = "codex_" + thread
    clients.read(111, thread)
    [target] = sessions.live()
    source = sessions.Session(
        "source", 901, "/work", "source", None, None, None, "original", True
    )
    manager = watcher.Watcher(terminals.backend())
    states = {
        sid: attention.Attention("done", auto_switch="all") for sid in ("source", key)
    }

    def snapshot(changed):
        current = event if changed else "none"
        if current == "approval":
            states[key].state = "waiting"
        if current == "disabled":
            states[key].auto_switch = "off"
        return watcher.Seen(
            100,
            [source, target],
            states,
            current != "unknown",
            20,
            99 if current == "typing" else 10,
            "source",
            None if current == "focus" else "source",
            roster.queue([target], states),
            None,
            current == "paused",
        )

    if event == "no_watch":

        def unavailable(paths):
            raise OSError("no watchers available")

        monkeypatch.setattr(watcher.publications, "watch", unavailable)

    original = snapshot(False)
    monkeypatch.setattr(manager.backend, "focused_title", lambda: "source")
    monkeypatch.setattr(watcher.idle, "seconds", lambda: watcher.time.time() - 10)
    monkeypatch.setattr(manager, "observe", lambda now, **kwargs: snapshot(True))
    monkeypatch.setattr(
        files, "take_cancel", lambda: "cancel" if event == "cancel" else None
    )
    manager.pending = files.Pending("source", key, "tab", "done", 90, 95)
    manager._switch(manager.pending, original)
    assert clients.targets == (["111"] if event == "none" else [])


def test_repeated_approval(clients, monkeypatch):
    thread = str(uuid4())
    key = "codex_" + thread

    def send(event):
        codex.record({"hook_event_name": event, "session_id": thread, "turn_id": "one"})
        clients.read(111, thread)

    send("UserPromptSubmit")
    send("PermissionRequest")
    first = attention.recorded(key)
    send("PermissionRequest")
    assert attention.recorded(key).at == first.at
    attention.mark_served(key)
    clients.read(111, thread)
    assert attention.recorded(key).served
    send("UserPromptSubmit")
    assert attention.recorded(key).served
    send("PermissionRequest")
    assert not attention.recorded(key).served
    assert main(["next"]) == 0
    assert clients.targets == ["111"]
    assert attention.recorded(key).served
    send("Interrupt")
    assert not roster.queue(sessions.live(), attention.all_recorded())


@pytest.mark.parametrize("mixed", [False, True])
def test_ambiguous_restore(clients, mixed):
    from cc_tty import registry, restore

    thread = str(uuid4())
    key = "codex_" + thread
    record = registry.SessionRecord(
        agent="codex",
        session_id=key,
        claude_pid=501,
        proc_start="dead",
        terminal_pid=503,
        terminal_start="gone",
        cwd=str(codex.home().parent),
    )
    assert record.save()
    assert [r.session_id for r in restore.from_registry(0)] == [key]
    clients.read(111, thread)
    assert restore.from_registry(0) == []
    if mixed:
        record.claude_pid = 222
        record.proc_start = "start-222"
        state.write_json(codex._index(), [state.as_data(record)])
    else:
        clients.read(222, thread)
    assert not sessions.live()
    assert restore.from_registry(0) == []
    clients.table.clear()
    assert [r.session_id for r in restore.from_registry(0)] == [key]


@pytest.mark.parametrize(
    "event",
    ["none", "before", "during", "trail", "focus", "pause", "approval", "cleared"],
)
def test_shared_return(clients, monkeypatch, event):
    from cc_tty.waiting import files, moves

    thread = str(uuid4())
    key = "codex_" + thread
    clients.read(111, thread)
    [target] = sessions.live()
    source = sessions.Session(
        "source", 901, "/work", "source", None, None, None, "original", True
    )
    manager = watcher.Watcher(terminals.backend())
    manager.home = key
    manager.switched_while_idle = True
    trail = files.Trail([key, "source"], ["tab", "source"], 1, 60, True)
    states = {
        "source": attention.Attention("waiting", auto_switch="all"),
        key: attention.Attention("working", auto_switch="all"),
    }

    def snapshot(change):
        return watcher.Seen(
            100,
            [source, target],
            {**states, key: attention.Attention("waiting")}
            if change == "approval"
            else states,
            True,
            40,
            {"before": 70, "during": 99}.get(change, 10),
            "source",
            None if change == "focus" else "source",
            [],
            None if change == "trail" else trail,
            change == "pause",
        )

    original = snapshot("none")
    if event != "cleared":
        files.write_trail(trail)
    monkeypatch.setattr(manager.backend, "focused_title", lambda: "source")
    monkeypatch.setattr(watcher.idle, "seconds", lambda: watcher.time.time() - 10)
    monkeypatch.setattr(manager, "observe", lambda now, **kwargs: snapshot(event))
    returned = []
    monkeypatch.setattr(moves, "put_back", returned.append)
    manager.pending = files.Pending("source", key, "tab", files.RETURN, 90, 95)
    assert (
        watcher.decide(original, manager.pending, key, True).switch == manager.pending
    )
    manager._switch(manager.pending, original)
    assert clients.targets == (["111"] if event == "none" else [])
    assert returned == (["source"] if event == "none" else [])


@pytest.mark.parametrize("event", ["updated", "failed", "same"])
def test_publish_after_attention(clients, monkeypatch, event):
    thread = str(uuid4())
    key = "codex_" + thread
    source = bindings.path(clients.env[111]["CC_TTY_CLIENT"])

    def send(name):
        codex.record({"hook_event_name": name, "session_id": thread, "turn_id": "one"})

    send("Stop")
    clients.read(111, thread)
    old = state.read_json(source)["read"]
    assert attention.recorded(key).state == "done"
    if event != "same":
        send("PermissionRequest")
    original = attention.display
    seen = []

    def pause(*args):
        seen.append((state.read_json(source)["read"], attention.recorded(key).state))
        if event == "failed":
            raise OSError("unable to publish")
        return original(*args)

    monkeypatch.setattr(attention, "display", pause)
    clients.read(111, thread)
    assert seen == [(old, "done")]
    assert (state.read_json(source)["read"] > old) == (event != "failed")
    assert attention.recorded(key).state == (
        "waiting" if event == "updated" else "done"
    )


@pytest.mark.parametrize(
    "event",
    [
        "none",
        "typing",
        "approval",
        "focus",
        "unknown",
        "during_idle",
        "during_read",
        "late_key",
        "late_idle",
        "late_focus",
        "late_approval",
        "late_resume",
        "pause",
    ],
)
@pytest.mark.parametrize("answer", [False, True])
def test_shared_confirmation_order(clients, monkeypatch, event, answer):
    from cc_tty.waiting import files

    thread = str(uuid4())
    key = "codex_" + thread
    clients.read(111, thread)
    [target] = sessions.live()
    source = sessions.Session(
        "source", 901, "/work", "source", None, None, None, "original", True
    )
    manager = watcher.Watcher(terminals.backend())
    now = watcher.time.time()
    queried = False
    sampled = False
    keypress = None
    late = False

    def trail():
        nonlocal late
        late = True
        return

    def paused():
        nonlocal keypress
        if event == "late_key":
            keypress = watcher.time.time()
        return 121 if event == "pause" else None

    monkeypatch.setattr(files, "read_trail", trail)
    monkeypatch.setattr(files, "paused_until", paused)

    def title():
        nonlocal queried
        queried = True
        return (
            None
            if event == "focus" or (sampled and event == "late_focus")
            else "source"
        )

    def states():
        nonlocal keypress
        if queried and event == "during_read":
            keypress = watcher.time.time()
        return {
            "source": attention.Attention("working", auto_switch="all"),
            key: attention.Attention(
                "waiting"
                if (queried and event == "approval")
                or (sampled and event == "during_idle")
                or (late and event == "late_approval")
                else "done",
                auto_switch="all",
            ),
        }

    monkeypatch.setattr(manager.backend, "focused_title", title)
    monkeypatch.setattr(
        sessions,
        "live",
        lambda: [source] if late and event == "late_resume" else [source, target],
    )
    monkeypatch.setattr(attention, "all_recorded", states)

    def idle():
        nonlocal sampled
        sampled = True
        if queried and event == "unknown":
            return None
        return (
            0
            if (queried and event == "typing") or (late and event == "late_idle")
            else 40
        )

    monkeypatch.setattr(watcher.idle, "seconds", idle)
    monkeypatch.setattr(files, "last_keystroke", lambda: keypress)
    seen = watcher.Seen(
        now,
        [source, target],
        states(),
        True,
        40,
        now - 40,
        "source",
        "source",
        [],
        None,
        False,
    )
    if answer:
        files.write_answering(files.Answering("source", key, now - 5, True))
        manager.answered = ("source", now - 3)
        manager._back_from_answer(seen)
    else:
        manager.pending = files.Pending("source", key, "tab", "done", now - 6, now - 1)
        manager._switch(manager.pending, seen)
    assert clients.targets == (["111"] if event == "none" else [])


@pytest.mark.parametrize(
    "options",
    [
        [
            "-c",
            'tui.status_line=["model"]',
            "resume",
            "--last",
            "-c",
            'tui.status_line=["context-remaining"]',
        ],
        [
            "resume",
            "--last",
            "--config",
            'tui.status_line = ["context-remaining","model","context-remaining"]',
        ],
        [
            "fork",
            "--last",
            '--config=tui.status_line=["context-remaining","model","context-remaining"]',
        ],
        ['-ctui.status_line=["context-remaining","model","context-remaining"]'],
        ["-c=tui.status_line=['context-remaining',]"],
        ["--config", "tui.status_line=[]"],
        ["-c", "model=example", "--", '-ctui.status_line=["model"]'],
        ["tui.status_line=[0]"],
    ],
)
def test_launch_overrides(options, monkeypatch, isolated_home):
    import ast

    monkeypatch.setenv("GHOSTTY_SURFACE_ID", "abc")
    monkeypatch.setenv("TERM_PROGRAM", "ghostty")
    for name in ("STY", "TMUX"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(procs, "tty_of", lambda pid: "/dev/pts/2")
    monkeypatch.setattr(agents, "executable", lambda agent: "/bin/codex")
    monkeypatch.setattr(procs, "proc_start", lambda pid: "start")
    monkeypatch.setattr(
        "cc_tty.commands.codex.subprocess.run",
        lambda *a, **kw: SimpleNamespace(returncode=0),
    )

    def execute(cmd, args, env):
        token = env["CC_TTY_CLIENT"]
        assert args[1:5] == ["--remote", "unix://", "-c", marker.override(token)]
        assert len(args[5:]) == len(options)
        prompt = False
        for old, new in zip(options, args[5:]):
            prompt |= old == "--" or old == "tui.status_line=[0]"
            if prompt or "tui.status_line" not in old:
                assert old == new
                continue
            assert old.split("[")[0] == new.split("[")[0]
            before = ast.literal_eval(old[old.index("[") :])
            after = ast.literal_eval(new[new.index("[") :])
            assert marker.decode(after) == token
            thread = {
                "model": {"display_name": "test"},
                "usage": {"context": {"used_percentage": 15}},
            }
            assert statusline.left(
                {"config": {"statusline_items": after}}, thread
            ) == statusline.left({"config": {"statusline_items": before}}, thread)
        raise SystemExit(0)

    monkeypatch.setattr(os, "execve", execute)
    with pytest.raises(SystemExit):
        main(["codex", *options])


@pytest.mark.parametrize(
    "table",
    [
        '{status_line=["context-remaining"],animations=false}',
        '{animations=false, "status_line" = ["context-remaining"]}',
        "{'status_line'=['context-remaining']}",
        '{status_line_provider={server="test",tool="statusline"}}',
        "{}",
    ],
)
def test_inline_table(table):
    import ast

    token = uuid4().hex
    _, override = marker.options(["--config", "tui=" + table], token)
    items = ast.literal_eval(override[override.index("[") : override.index("]") + 1])
    assert marker.decode(items) == token
    assert marker.visible(items) == (
        ["context-remaining"] if "context-remaining" in table else marker.DEFAULT
    )
    assert ("animations=false" in override) == ("animations=false" in table)


@pytest.mark.parametrize(
    "profile", [[], ["--profile", "lab"], ["--profile=lab"], ["-plab"], ["-p", "lab"]]
)
def test_configured_layout(profile, monkeypatch, isolated_home):
    from cc_tty.commands import codex as launcher

    monkeypatch.setenv("CODEX_HOME", str(isolated_home))
    monkeypatch.delenv("CODEX_PROFILE", raising=False)
    (isolated_home / "config.toml").write_text(
        '[tui]\nstatus_line=["reasoning","reasoning"]\n'
    )
    (isolated_home / "lab.config.toml").write_text(
        "[tui]\nstatus_line=[\n 'context-remaining', # details\n 'model',\n]\n"
    )
    expected = ["context-remaining", "model"] if profile else ["reasoning", "reasoning"]
    assert launcher.layout(profile) == expected
    assert launcher.layout(["--profile", "missing"]) == ["reasoning", "reasoning"]
    assert launcher.layout(["--", "--profile=lab"]) == ["reasoning", "reasoning"]


def test_truncated_tag():
    token = "c0000000000040008000000000000000"
    items = json.loads(marker.override(token).split("=", 1)[1])
    assert marker.decode(items) == token
    assert marker.decode(items[1:]) is None


@pytest.mark.parametrize("event", ["claude", "codex", "unsupported"])
def test_question_during_return(clients, monkeypatch, event):
    from cc_tty.waiting import files

    thread = str(uuid4())
    key = "codex_" + thread
    clients.read(111, thread)
    [origin] = sessions.live()
    source = sessions.Session(
        "source", 901, "/work", "source", None, None, None, "original", True
    )
    other = sessions.Session(
        "other",
        902,
        "/work",
        "other",
        None,
        None,
        None,
        "next",
        event != "unsupported",
        agent="codex" if event == "codex" else "claude",
    )
    manager = watcher.Watcher(terminals.backend())
    states = {
        "source": attention.Attention("working"),
        key: attention.Attention("done"),
    }
    before = watcher.Seen(
        100, [source, origin], states, True, 40, 60, "source", "source", [], None, False
    )
    after = watcher.Seen(
        102,
        [source, origin, other],
        {**states, "other": attention.Attention("waiting")},
        True,
        42,
        60,
        "source",
        "source",
        [],
        None,
        False,
    )
    monkeypatch.setattr(manager.backend, "focused_title", lambda: "source")
    monkeypatch.setattr(watcher.idle, "seconds", lambda: watcher.time.time() - 10)
    monkeypatch.setattr(manager, "observe", lambda now, **kwargs: after)
    current = files.Answering("source", key, 95, True)
    files.write_answering(current)
    manager.answered = ("source", 97)
    manager._back_from_answer(before)
    if event == "claude":
        assert not clients.targets
        assert files.read_answering() == current
        manager._back_from_answer(after)
        assert clients.targets == ["next"]
        assert files.read_answering().target == "other"
    else:
        assert clients.targets == ["111"]
        assert files.read_answering() is None


@pytest.mark.parametrize("kind", ["home", "return"])
def test_shared_approval_blocks_return(clients, kind):
    from cc_tty.waiting import files

    thread = str(uuid4())
    key = "codex_" + thread
    clients.read(111, thread)
    [origin] = sessions.live()
    source = sessions.Session(
        "source", 901, "/work", "source", None, None, None, "original", True
    )
    states = {
        sid: attention.Attention("working", auto_switch="all")
        for sid in ("source", key)
    }
    trail = (
        files.Trail([key, "source"], ["tab", "source"], 1, 60, True)
        if kind == "return"
        else None
    )
    seen = watcher.Seen(
        100,
        [source, origin],
        states,
        True,
        40,
        60,
        "source",
        "source",
        [],
        trail,
        False,
    )
    pending = watcher.decide(seen, None, key, False).announce
    assert pending.kind == kind
    states[key].state = "waiting"
    seen.now = 110
    assert watcher.decide(seen, None, key, False).announce is None
    assert watcher.decide(seen, pending, key, False).call_off


@pytest.mark.parametrize("event", ["quiet", "typing", "approval", "question", "resume"])
@pytest.mark.parametrize("answer", [False, True])
def test_move_after_ownership_scan(clients, monkeypatch, event, answer):
    from cc_tty.waiting import files

    thread = str(uuid4())
    key = "codex_" + thread
    clients.read(111, thread)
    [target] = sessions.live()
    source = sessions.Session(
        "source", 901, "/work", "source", None, None, None, "original", True
    )
    other = sessions.Session(
        "other", 902, "/work", "other", None, None, None, "next", True
    )
    manager = watcher.Watcher(terminals.backend())
    now = watcher.time.time()
    scans = 0

    def owns(pid, sid):
        nonlocal scans
        scans += 1
        if scans == 2 and event == "resume":
            clients.read(111, str(uuid4()))
        return True

    def states():
        return {
            "source": attention.Attention("working", auto_switch="all"),
            "other": attention.Attention(
                "waiting" if scans >= 2 and event == "question" else "working",
                auto_switch="all",
            ),
            key: attention.Attention(
                "waiting" if scans >= 2 and event == "approval" else "done",
                auto_switch="all",
            ),
        }

    live = [source, target, other]
    monkeypatch.setattr(codex, "owns", owns)
    monkeypatch.setattr(manager.backend, "focused_title", lambda: "source")
    monkeypatch.setattr(sessions, "live", lambda: live)
    monkeypatch.setattr(attention, "all_recorded", states)
    monkeypatch.setattr(
        watcher.idle, "seconds", lambda: 0 if scans >= 2 and event == "typing" else 40
    )
    seen = watcher.Seen(
        now, live, states(), True, 40, now - 40, "source", "source", [], None, False
    )
    if answer:
        files.write_answering(files.Answering("source", key, now - 5, True))
        manager.answered = ("source", now - 3)
        manager._back_from_answer(seen)
        if event == "question":
            assert files.read_answering() is not None
    else:
        manager.pending = files.Pending("source", key, "tab", "done", now - 6, now - 1)
        manager._switch(manager.pending, seen)
    assert clients.targets == (["111"] if event == "quiet" else [])


@pytest.mark.parametrize(
    "event",
    [
        "quiet",
        "approval",
        "question",
        "pause",
        "manual",
        "focus",
        "exit",
        "exit_final",
        "title_typing",
        "refresh_other",
        "double_refresh",
        "scan_typing",
        "scan_question",
        "scan_duplicate",
        "priority_typing",
        "refresh_typing",
        "refresh_question",
        "refresh_duplicate",
        "expired_title",
        "expired_idle",
        "still_fresh",
        "records_typing",
        "unknown_idle",
        "focus_final",
        "focus_during_idle",
        "typing_during_recheck",
        "typing_final",
        "resume_final",
        "binding_typing",
        "binding_resume",
        "late_resume",
        "late_duplicate",
        "late_key",
        "reuse_final",
        "exec_final",
        "new_args_final",
        "reuse",
        "duplicate",
        "unsupported",
        "new",
        "hold",
        "unrelated",
        "cancel_read",
    ],
)
def test_publication_during_final_sample(clients, monkeypatch, event):
    from cc_tty.waiting import files

    thread = str(uuid4())
    key = "codex_" + thread

    def send(name):
        codex.record({"hook_event_name": name, "session_id": thread, "turn_id": "one"})
        clients.read(111, thread)

    previous = str(uuid4())
    clients.read(111, previous)
    send("Stop")
    attention.set_options(key, "all")
    [target] = sessions.live()
    sibling = str(uuid4())
    during_read = (
        "double_refresh",
        "refresh_typing",
        "refresh_question",
        "scan_typing",
        "scan_question",
        "scan_duplicate",
        "priority_typing",
    )
    if event in (*during_read, "refresh_other", "refresh_duplicate"):
        clients.read(222, sibling)
    if event == "duplicate":
        clients.read(222, thread)
        clients.read(222, str(uuid4()))
    source = sessions.Session(
        "source", 901, "/work", "source", None, None, None, "original", True
    )
    other = sessions.Session(
        "other", 902, "/work", "other", None, None, None, "next", True
    )
    attention.record("source", "working", auto_switch="all")
    manager = watcher.Watcher(terminals.backend())
    now = watcher.time.time()
    samples = 0
    title = "source"

    typed = False
    reads = 0
    refreshed = False
    original = state.read_json

    def read_binding(path):
        nonlocal typed, reads, refreshed
        data = original(path)
        if samples >= 4 and path == bindings.path(target.launch) and not refreshed:
            refreshed = True
            if event == "double_refresh":
                clients.read(222, sibling)
            if event == "refresh_typing":
                typed = True
            if event == "refresh_question":
                attention.record("other", "waiting", auto_switch="all")
        if path == bindings.path(target.launch) and samples >= 2:
            reads += 1
            if reads == 2:
                if event == "binding_typing":
                    typed = True
                if event == "binding_resume":
                    clients.read(111, previous)
        return data

    monkeypatch.setattr(state, "read_json", read_binding)
    original_records = watcher._move_records
    injected = False

    def records():
        nonlocal typed, injected
        result = original_records()
        if samples >= 4 and not injected:
            injected = True
            if event == "scan_typing":
                typed = True
            if event == "scan_question":
                attention.record("other", "waiting", auto_switch="all")
            if event == "scan_duplicate":
                clients.read(222, thread)
        return result

    monkeypatch.setattr(watcher, "_move_records", records)
    original_version = attention.version

    def version(*args):
        nonlocal typed
        result = original_version(*args)
        if samples >= 3:
            if samples >= 4 and event == "priority_typing":
                typed = True
            if event == "records_typing":
                typed = True
            if event == "late_resume":
                clients.read(111, previous)
            if event == "late_duplicate":
                clients.read(222, thread)
            if event == "late_key":
                state.write_text(files.state_dir() / "keyboard", str(now + 2))
        return result

    monkeypatch.setattr(attention, "version", version)

    def idle():
        nonlocal samples, title
        samples += 1
        if samples == 3:
            if event == "focus_final":
                title = "elsewhere"
            if event == "typing_final":
                return 0
            if event == "resume_final":
                clients.read(111, previous)
        if samples == 4 and event in during_read:
            clients.read(222, sibling)
        if samples == 4 and event == "focus_during_idle":
            title = "elsewhere"
        if samples == 4 and event == "unknown_idle":
            return None
        if samples == 4 and event == "expired_idle":
            clients.now[0] += bindings.TTL
        if samples == 3 and event == "exit_final":
            clients.table.pop(111)
        if samples == 3 and event == "exec_final":
            clients.table[111] = procs.ProcInfo(101, "sh", "start-111")
        if samples == 3 and event == "new_args_final":
            clients.overrides[111] = "tui.status_line=[]"
        if samples == 3 and event == "reuse_final":
            clients.table[111] = procs.ProcInfo(101, "codex", "new")
        if samples == 2 and event == "approval":
            send("PermissionRequest")
        if samples == 2 and event == "question":
            attention.record("other", "waiting", auto_switch="all")
        if samples == 2:
            if event == "new":
                live.append(other)
                attention.record("other", "waiting", auto_switch="all")
            if event == "unrelated":
                clients.read(222, str(uuid4()))
            if event == "hold":
                files.pause(60)
                attention.record("other", "waiting", auto_switch="all")
            if event == "pause":
                files.pause(60)
            if event == "manual":
                files.take_over()
            if event == "focus":
                title = "elsewhere"
            if event == "exit":
                clients.table.pop(111)
            if event == "reuse":
                clients.table[111] = procs.ProcInfo(101, "codex", "new")
            if event == "duplicate":
                clients.read(222, thread)
            if event == "unsupported":
                attention.record("other", "waiting", auto_switch="all")
        return 0 if typed else 40

    other.in_supported_terminal = event != "unsupported"
    live = [source, target] if event == "new" else [source, target, other]

    def cancel():
        if samples == 2 and event == "cancel_read":
            attention.record("other", "waiting", auto_switch="all")

    monkeypatch.setattr(files, "take_cancel", cancel)

    def focused_title():
        nonlocal typed
        if samples >= 3 and event == "expired_title":
            clients.now[0] += bindings.TTL
        if samples == 3 and event == "still_fresh":
            clients.now[0] += bindings.TTL - 0.1
        if samples == 3 and event == "refresh_other":
            clients.read(222, sibling)
        if samples >= 3 and event == "refresh_duplicate":
            clients.read(222, thread)
        if samples >= 4 and event == "typing_during_recheck":
            typed = True
        if samples >= 3 and event == "title_typing":
            typed = True
        return title

    monkeypatch.setattr(manager.backend, "focused_title", focused_title)
    monkeypatch.setattr(watcher.idle, "watch_input", lambda: nullcontext(lambda: typed))
    monkeypatch.setattr(sessions, "live", lambda: live)
    monkeypatch.setattr(watcher.idle, "seconds", idle)
    seen = watcher.Seen(
        now,
        live,
        attention.all_recorded(),
        True,
        40,
        now - 40,
        "source",
        "source",
        [],
        None,
        False,
    )
    files.write_answering(files.Answering("source", key, now - 5, True))
    manager.answered = ("source", now - 3)
    manager._back_from_answer(seen)
    assert clients.targets == (
        ["111"]
        if event
        in (
            "quiet",
            "unsupported",
            "unrelated",
            "still_fresh",
            "refresh_other",
            "double_refresh",
        )
        else []
    )
    assert (files.read_answering() is not None) == (
        event
        in (
            "question",
            "new",
            "hold",
            "cancel_read",
            "refresh_question",
            "scan_question",
        )
    )
    if event == "hold":
        manager._back_from_answer(manager.observe(watcher.time.time()))
        assert not clients.targets


@pytest.mark.parametrize("event", ["quiet", "typing", "approval", "focus_during_idle"])
def test_mac_lookup_before_confirmation(clients, monkeypatch, event):
    from cc_tty.waiting import files

    thread = str(uuid4())
    key = "codex_" + thread

    def send(name):
        codex.record({"hook_event_name": name, "session_id": thread, "turn_id": "one"})
        clients.read(111, thread)

    send("Stop")
    attention.set_options(key, "all")
    [target] = sessions.live()
    source = sessions.Session(
        "source", 901, "/work", "source", None, None, None, "original", True
    )
    attention.record("source", "working", auto_switch="all")
    manager = watcher.Watcher(macos.MacOSBackend())
    now = watcher.time.time()
    typed = False

    samples = 0
    title = "source"

    def idle():
        nonlocal samples, title
        samples += 1
        if samples == 4 and event == "focus_during_idle":
            title = "elsewhere"
        return 0 if typed else 40

    def apple(script, *args):
        nonlocal typed
        if script == macos.LIST_TERMINAL_TTYS:
            return "a\t/dev/ttys111"
        if script == macos.FOCUSED_TITLE:
            return title
        if (
            script == macos.FOCUS_AT
            and "name of front window" in script
            and title != args[4]
        ):
            return ""
        if "repeat with w in windows" in script:
            typed = event == "typing"
            if event == "approval":
                send("PermissionRequest")
            if args[0] == "locate":
                return "1\t2\t3"
        clients.targets.append(args)
        return "ok"

    live = [source, target]
    monkeypatch.setattr(macos, "osascript", apple)
    monkeypatch.setattr(sessions, "live", lambda: live)
    monkeypatch.setattr(watcher.idle, "seconds", idle)
    seen = watcher.Seen(
        now,
        live,
        attention.all_recorded(),
        True,
        40,
        now - 40,
        "source",
        "source",
        [],
        None,
        False,
    )
    manager.pending = files.Pending("source", key, "tab", "done", now - 6, now - 1)
    manager._switch(manager.pending, seen)
    assert clients.targets == (
        [("a", "1", "2", "3", "source")] if event == "quiet" else []
    )


@pytest.mark.parametrize("event", ["quiet", "exit", "typing", "resume"])
def test_no_process_query_after_input(clients, monkeypatch, event):
    from cc_tty.waiting import files

    thread = str(uuid4())
    key = "codex_" + thread
    other = str(uuid4())
    clients.read(111, other)
    clients.read(111, thread)
    [target] = sessions.live()
    source = sessions.Session(
        "source", 901, "/work", "source", None, None, None, "original", True
    )
    manager = watcher.Watcher(terminals.backend())
    attention.record("source", "working", auto_switch="all")
    now = watcher.time.time()
    samples = 0
    late = False

    def idle():
        nonlocal samples
        samples += 1
        return 0 if late and event == "typing" else 40

    if event == "quiet":
        from contextlib import contextmanager

        @contextmanager
        def watch(pid):
            yield lambda: pid == 111
            assert clients.targets == ["111"]  # still armed through dispatch

        monkeypatch.setattr(procs, "watch_process", watch)

    def intercept(original, pid, *args):
        nonlocal late
        result = original(pid, *args)
        if pid == 111 and samples >= 3 and not late and event != "quiet":
            late = True
            if event == "exit":
                clients.table.pop(pid)
            if event == "resume":
                clients.read(pid, other)
        return result

    from functools import partial

    for name in ("is_alive", "info", "_codex_args"):
        monkeypatch.setattr(procs, name, partial(intercept, getattr(procs, name)))
    monkeypatch.setattr(manager.backend, "focused_title", lambda: "source")
    monkeypatch.setattr(watcher.idle, "seconds", idle)
    live = [source, target]
    monkeypatch.setattr(sessions, "live", lambda: live)
    seen = watcher.Seen(
        now,
        live,
        attention.all_recorded(),
        True,
        40,
        now - 40,
        "source",
        "source",
        [],
        None,
        False,
    )
    files.write_answering(files.Answering("source", key, now - 5, True))
    manager.answered = ("source", now - 3)
    manager._back_from_answer(seen)
    assert not late
    assert clients.targets == ["111"]


@pytest.mark.parametrize("event", ["quiet", "exit", "exec", "immediate", "missing"])
def test_client_watch(monkeypatch, event):
    changed = []
    closed = []

    class Queue:
        def close(self):
            closed.append(True)

        def control(self, changes, count, timeout):
            assert count == 1
            assert timeout == 0
            if changes:
                assert changes == [(111, 1, 2, 12)]
                if event == "missing":
                    raise ProcessLookupError
                if event == "immediate":
                    return ["exit"]
            return changed

    monkeypatch.setattr(procs, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(
        procs,
        "select",
        SimpleNamespace(
            kqueue=Queue,
            kevent=lambda pid, filter, flags, fflags: (pid, filter, flags, fflags),
            KQ_FILTER_PROC=1,
            KQ_EV_ADD=2,
            KQ_NOTE_EXIT=4,
            KQ_NOTE_EXEC=8,
        ),
    )
    if event == "missing":
        with pytest.raises(ProcessLookupError), procs.watch_process(111):
            pytest.fail("unavailable process accepted")
    else:
        with procs.watch_process(111) as alive:
            if event in ("exit", "exec"):
                changed.append(event)
            assert alive() == (event == "quiet")
    assert closed == [True]


def test_publication_watch(tmp_path):
    from cc_tty.waiting import publications

    state.write_json(tmp_path / "test.json", {"value": 0})
    before = set(os.listdir("/dev/fd"))
    with publications.watch([tmp_path]) as changed:
        assert not changed()
        state.write_json(tmp_path / "test.json", {"value": 1})
        assert changed()
        assert not changed()
        state.write_json(tmp_path / "test.json", {"value": 2})
        assert changed()
    assert set(os.listdir("/dev/fd")) == before

    partial = publications.watch([tmp_path, tmp_path / "missing"])
    with pytest.raises(FileNotFoundError), partial:
        pytest.fail("partial setup should abort")
    assert set(os.listdir("/dev/fd")) == before


@pytest.mark.parametrize(
    "event",
    [
        "quiet",
        "slow",
        "missing",
        "typing",
        "focus",
        "during_query",
        "delayed_input",
        "late_input",
        "previous_input",
        "missing_focus_bus",
        "late_focus",
    ],
)
def test_linux_source_guard(monkeypatch, event):
    backend = linux.LinuxBackend()
    title = None if event == "focus" else "tab"
    targets = []
    closed = []
    recent = False

    def focused_title():
        nonlocal recent
        if event == "late_input":
            recent = True
        return title

    monkeypatch.setattr(backend, "focused_title", focused_title)
    monkeypatch.setattr(linux, "terminal_pid", lambda: 42)

    def watch(pid):
        if event == "missing_focus_bus":
            raise linux.dbus.Error("accessibility bus unavailable")
        return nullcontext(lambda: title != "tab")

    monkeypatch.setattr(linux.a11y, "watch_focus", watch)
    monkeypatch.setattr(backend, "present_surface", targets.append)
    monkeypatch.setattr(bindings, "confirm", lambda _: True)

    class Bus:
        def __init__(self, address):
            assert address == "bus"

        def call(self, *args):
            nonlocal title
            assert args[-1] == "AddUserActiveWatch"
            if event == "missing":
                raise linux.dbus.Error("Mutter unavailable")
            if event == "during_query":
                title = "editor"
            if event == "slow":
                linux.time.sleep(0.06)
            return [42]

        def pending(self):
            return event == "typing"

        def close(self):
            closed.append(True)

    def idle_reply(*args):
        nonlocal title
        if event == "late_focus":
            title = "editor"
        if event == "previous_input":
            return 12
        return 1 if recent or event == "delayed_input" else 40000

    monkeypatch.setattr(linux.dbus, "call_uint", idle_reply)
    monkeypatch.setattr(linux.dbus, "session_address", lambda: "bus")
    monkeypatch.setattr(linux.dbus, "Connection", Bus)
    started = linux.time.monotonic() - 0.02
    backend.focus(
        SimpleNamespace(terminal_id="111"),
        allowed=lambda: "tab" if backend.source_active("tab", started) else None,
    )
    assert targets == (["111"] if event in ("quiet", "slow") else [])
    assert closed == [True]


def _key_client(clients, monkeypatch):
    from cc_tty.codex_keys import Navigator

    pid = os.getpid()
    clients.table[pid] = procs.ProcInfo(1, "cc-tty", "relay")
    clients.table[111] = procs.ProcInfo(pid, "codex", "start-111")
    clients.devices[pid] = "/dev/outer"
    clients.env[pid] = clients.env[111].copy()
    token = clients.env[111]["CC_TTY_CLIENT"]
    path = bindings.path(token)
    data = state.read_json(path)
    data.update(relay=pid, relay_start="relay", outer_tty="/dev/outer")
    state.write_json(path, data)
    a, b = sorted([str(uuid4()), str(uuid4())])
    clients.read(111, a)
    nav = Navigator(token)
    assert not nav.take("C")
    clients.read(222, b)
    clients.read(111, a)
    assert (
        bindings.terminal_device(next(s for s in sessions.live() if s.pid == 111))
        == "/dev/outer"
    )
    return nav, path


@pytest.mark.parametrize(
    "event",
    ["normal", "resume", "lost", "target-resume", "ambiguous", "expired", "background"],
)
def test_keys_across_windows(clients, monkeypatch, event):
    from cc_tty.codex_keys import Input

    nav, path = _key_client(clients, monkeypatch)
    if event == "resume":
        clients.active[111] = str(uuid4())
    if event == "target-resume":
        clients.active[222] = str(uuid4())
    if event == "lost":
        clients.devices[222] = "/dev/changed"
    if event == "background":
        monkeypatch.setattr(procs, "foreground", lambda pid: pid != os.getpid())
    if event == "ambiguous":
        clients.read(222, clients.active[111])
    if event == "expired":
        clients.now[0] += bindings.TTL
    seq = b"\x1b[1;5C"
    typed = Input(nav.take).feed(b"draft" + seq)
    if event == "expired":
        assert typed == b"draft" + seq
        return
    assert typed == b"draft"
    nav.worker.join(3)
    assert clients.targets == (["222"] if event == "normal" else [])
    assert "draft" not in path.read_text()


def test_each_chord_across_shared_windows(clients, monkeypatch):
    from cc_tty.codex_keys import Input

    nav, _ = _key_client(clients, monkeypatch)
    stream = Input(nav.take)
    for letter in "CDHFBA":
        if letter in "BA":
            event = "UserPromptSubmit" if letter == "B" else "PermissionRequest"
            codex.record(
                {
                    "hook_event_name": event,
                    "session_id": clients.active[222],
                    "turn_id": "one",
                }
            )
            clients.read(222, clients.active[222])
            clients.read(111, clients.active[111])
        clients.targets.clear()
        assert stream.feed(b"draft\x1b[1;5" + letter.encode() + b"!") == b"draft!"
        nav.worker.join(3)
        assert clients.targets == ([] if letter == "H" else ["222"])


def test_focus_loss_during_confirmation(clients, monkeypatch):
    from cc_tty.codex_keys import Input

    nav, _ = _key_client(clients, monkeypatch)
    stream = Input(nav.take, nav.cancel)
    refresh = bindings.time.sleep

    def leave(delay):
        assert stream.feed(b"\x1b[") == b""
        assert stream.feed(b"O") == b"\x1b[O"
        refresh(delay)

    monkeypatch.setattr(bindings.time, "sleep", leave)
    assert stream.feed(b"\x1b[1;5C") == b""
    nav.worker.join(3)
    assert clients.targets == []
    monkeypatch.setattr(bindings.time, "sleep", refresh)
    assert stream.feed(b"\x1b[I\x1b[1;5C") == b"\x1b[I"
    nav.worker.join(3)
    assert clients.targets == ["222"]


def test_key_after_cancel(clients, monkeypatch):
    from cc_tty.codex_keys import Input

    nav, _ = _key_client(clients, monkeypatch)
    stream = Input(nav.take, nav.cancel)
    pending = []

    class Held:
        def __init__(self, *, target, args, daemon):
            self.args = args

        def start(self):
            pending.append(self.args)

        def is_alive(self):
            return True

    monkeypatch.setattr("cc_tty.codex_keys.threading.Thread", Held)
    key = b"\x1b[1;5C"
    assert stream.feed(key * 2) == b""
    assert len(pending) == 1
    assert stream.feed(b"\x1b[O\x1b[I" + key) == b"\x1b[O\x1b[I"
    assert len(pending) == 2
    nav.move(*pending[0])
    assert not clients.targets
    nav.move(*pending[1])
    assert clients.targets == ["222"]
