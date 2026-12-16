from __future__ import annotations

import json
import os
import shlex
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from cc_tty import codex, procs, registry, runs
from cc_tty.cli import main

UUID = "01a27e4e-4326-7991-84a2-91f87359cffc"
KEY = f"codex_{UUID}"
DEAD = 2**22 + 1


@pytest.fixture
def thread(isolated_home, monkeypatch):
    home = isolated_home / "codex home"
    rollout = home / "sessions" / "2026" / "12" / "16" / f"rollout-now-{UUID}.jsonl"
    rollout.parent.mkdir(parents=True)
    rollout.write_text(
        json.dumps({"type": "session_meta", "payload": {"id": UUID}}) + "\n"
    )
    binary = isolated_home / "codex"
    binary.write_text("#!/bin/sh\n")
    binary.chmod(0o700)
    monkeypatch.setenv("PATH", str(isolated_home) + os.pathsep + os.environ["PATH"])
    repo = isolated_home / "new repo"
    repo.mkdir()
    record = registry.SessionRecord(
        KEY,
        str(repo),
        agent="codex",
        config_dir=str(home),
        transcript_path=str(rollout),
        claude_pid=DEAD,
        terminal_pid=DEAD,
        terminal_start="123",
        terminal="ghostty",
        terminal_id="0xab",
    )
    record.save()
    return record


def test_mixed_crash(thread, isolated_home, monkeypatch, capsys):
    registry.SessionRecord("one", str(isolated_home)).save()
    run = runs.create(
        "codex", thread.cwd, "codex -- old", name="work", session_id=KEY, prompt="old"
    )
    run.pid = DEAD
    run.save()
    main(["list", "--json"])
    result = json.loads(capsys.readouterr().out)
    assert sorted(c["agent"] for c in result) == ["claude", "codex"]
    main(["restore", "--dry-run"])
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2
    assert any("claude --resume one" in line for line in lines)
    assert shlex.split(next(line for line in lines if UUID in line)) == [
        "cd",
        thread.cwd,
        "&&",
        f"CODEX_HOME={thread.config_dir}",
        str(isolated_home / "codex"),
        "--no-daemon",
        "resume",
        UUID,
    ]
    opened = []
    terminal = SimpleNamespace(
        available=lambda: True, open_tabs=lambda cmds, target: opened.extend(cmds)
    )
    monkeypatch.setattr("cc_tty.terminals.backend", lambda: terminal)
    for _ in range(2):
        assert main(["restore", "--target", "new-window"]) == 0
    assert len(opened) == 2
    restored = {r.kind: r for r in runs.all_records() if r.awaited}
    assert restored["claude"].cwd == str(isolated_home)
    tab = restored["codex"]
    assert tab.session_id == KEY
    assert tab.cwd == thread.cwd
    assert tab.name == "work"
    assert runs.command_env(tab, {})["CODEX_HOME"] == thread.config_dir
    assert shlex.split(tab.command)[1:] == ["--no-daemon", "resume", UUID]
    assert tab.prompt is None


@pytest.mark.parametrize(
    "reason", ["closed", "running", "other-owner", "unknown", "terminal"]
)
def test_skips_live_closed_or_uncertain(thread, reason, capsys, monkeypatch):
    if reason == "closed":
        thread.ended_at = time.time()
        thread.end_reason = registry.CLOSED
    elif reason == "running":
        thread.claude_pid = os.getpid()
    elif reason == "other-owner":
        monkeypatch.setattr(codex, "live", lambda: [thread])
    elif reason == "unknown":
        thread.terminal_pid = None
    else:
        thread.terminal_pid = os.getpid()
        thread.terminal_start = procs.proc_start(os.getpid())
    thread.save()
    main(["restore", "--all", "--dry-run"])
    assert UUID not in capsys.readouterr().out
    if reason == "closed":
        main(["restore", "--closed", "--dry-run"])
        assert UUID in capsys.readouterr().out
    elif reason in ("terminal", "unknown"):
        main(["restore", KEY, "--dry-run"])
        assert UUID in capsys.readouterr().out


@pytest.mark.parametrize(
    "missing", ["rollout", "home", "metadata", "binary", "id", "invalid"]
)
def test_unavailable_thread_never_replays_prompt(
    thread, missing, isolated_home, capsys, monkeypatch
):
    registry.SessionRecord("one", str(isolated_home)).save()
    if missing == "rollout":
        Path(thread.transcript_path).unlink()
    if missing == "home":
        thread.config_dir = str(isolated_home)
    if missing == "metadata":
        Path(thread.transcript_path).write_text(
            '{"type":"session_meta","payload":{"id":"other"}}'
        )
    if missing == "binary":
        monkeypatch.setenv("PATH", str(isolated_home / "missing"))
    if missing == "invalid":
        Path(thread.transcript_path).write_text("oops")
    thread.save()
    if missing == "id":
        (registry.sessions_dir() / f"{KEY}.json").unlink()
        run = runs.create("codex", thread.cwd, "codex -- old", prompt="old")
        run.pid = DEAD
        run.save()
    assert main(["restore", "--target", "print"]) == 0
    output = capsys.readouterr()
    assert "skipped" in output.err
    assert "claude --resume one" in output.out
    assert len(output.out.splitlines()) == 1


def test_resumed_launcher_before_first_turn(thread, capsys):
    run = runs.create("codex", thread.cwd, "codex", session_id=KEY)
    run.restored_at = time.time() - 3600
    run.pid = os.getpid()
    run.save()
    main(["restore", "--all", "--dry-run"])
    assert UUID not in capsys.readouterr().out
    runs.end(run.run_id, runs.EXITED)
    main(["restore", "--dry-run"])
    assert UUID not in capsys.readouterr().out
    main(["restore", "--closed", "--dry-run"])
    assert UUID in capsys.readouterr().out


def _command(thread):
    run = runs.create("command", thread.cwd, "codex --no-daemon -- old")
    run.pid = DEAD
    run.created_at = thread.started_at - 10
    run.terminal_id = thread.terminal_id
    run.terminal_pid = thread.terminal_pid
    run.terminal_start = thread.terminal_start
    run.save()
    return run


@pytest.mark.parametrize("reason", ["normal", "lost", "pid", "missing"])
def test_manual_resume_binds_old_command(thread, monkeypatch, capsys, reason):
    run = _command(thread)
    if reason == "lost":
        run.lost_at = thread.started_at - 2
        run.save()
    if reason == "pid":
        thread.claude_pid = os.getpid()
        thread.proc_start = "older"
        thread.save()
    if reason == "missing":
        run.terminal_pid = None
        run.save()
    monkeypatch.setenv("GHOSTTY_SURFACE_ID", "0xdead")
    monkeypatch.setenv("TERM_PROGRAM", "ghostty")
    monkeypatch.setattr(
        procs, "codex_tui", lambda: (os.getpid(), procs.proc_start(os.getpid()))
    )
    monkeypatch.setattr(procs, "terminal_of", lambda pid: (123, "456"))
    codex.record(
        {
            "hook_event_name": "SessionStart",
            "session_id": UUID,
            "cwd": thread.cwd,
            "source": "resume",
        }
    )
    assert registry.get(KEY).terminal_id == "0xdead"
    main(["restore", "--all", "--dry-run"])
    assert "-- old" not in capsys.readouterr().out
    if reason == "missing":
        main(["restore", run.key, "--dry-run"])
        assert "-- old" in capsys.readouterr().out
    assert runs.get(run.run_id).session_id == (None if reason == "missing" else KEY)


@pytest.mark.parametrize("reason", ["terminal", "missing", "older", "newer"])
def test_unrelated_command_can_reuse_surface(thread, reason, capsys):
    run = _command(thread)
    if reason == "terminal":
        run.terminal_start = "another"
    elif reason == "missing":
        run.terminal_pid = None
    elif reason == "older":
        run.ended_at = thread.started_at - 2
        run.end_reason = runs.INTERRUPTED
    else:
        run.created_at = thread.started_at + 1
    run.command = "tail example.log"
    run.save()
    main(["restore", "--all", "--dry-run"])
    out = capsys.readouterr().out
    assert UUID in out
    if reason == "missing":
        assert "tail example.log" not in out
        main(["restore", run.key, "--dry-run"])
        out = capsys.readouterr().out
    assert "tail example.log" in out
    assert runs.get(run.run_id).session_id is None


def test_generic_tab_does_not_replace_recorded_thread(thread, capsys):
    _command(thread)
    main(["restore", "--dry-run"])
    out = capsys.readouterr().out
    assert UUID in out
    assert "-- old" not in out


def test_command_association_survives_resume(thread, capsys):
    run = _command(thread)
    runs.bind_command(runs.get(run.run_id), KEY)
    main(["restore", "--all", "--dry-run"])
    assert UUID in capsys.readouterr().out
    thread.terminal_id = "0xdead"
    thread.claude_pid = os.getpid()
    thread.save()
    main(["restore", "--all", "--dry-run"])
    assert "-- old" not in capsys.readouterr().out


@pytest.mark.parametrize("query", ["work", "code", KEY])
def test_uncertain_needs_complete_id(thread, query, capsys):
    run = runs.create("codex", thread.cwd, "codex", name="work", session_id=KEY)
    run.pid = DEAD
    run.save()
    thread.terminal_pid = None
    thread.save()
    main(["restore", query, "--dry-run"])
    assert (UUID in capsys.readouterr().out) == (query == KEY)


@pytest.mark.parametrize("owner", ["live", "missing", "gone"])
def test_lost_launcher_remembers_terminal(thread, owner, capsys, monkeypatch):
    run = runs.create("codex", thread.cwd, "codex", session_id=KEY)
    run.restored_at = time.time()
    run.pid = DEAD
    run.terminal_pid = {"live": 103, "missing": None, "gone": DEAD}[owner]
    run.terminal_start = "abc"
    run.save()
    monkeypatch.setattr(procs, "is_alive", lambda pid, start: pid == 103)
    main(["list"])
    assert (KEY in capsys.readouterr().out) == (owner == "gone")
    monkeypatch.setattr(procs, "is_alive", lambda pid, start: False)
    main(["restore", "--all", "--dry-run"])
    assert (UUID in capsys.readouterr().out) == (owner == "gone")
    main(["restore", KEY, "--dry-run"])
    assert UUID in capsys.readouterr().out


@pytest.mark.parametrize("reason", [runs.EXITED, runs.INTERRUPTED])
def test_failed_reopen_preserves_last_launch(thread, reason, capsys):
    run = runs.create("codex", thread.cwd, "codex", name="first", session_id=KEY)
    run.restored_at = time.time()
    run.pid = DEAD
    run.terminal_pid = DEAD
    run.terminal_start = "abc"
    run.save()
    runs.end(run.run_id, reason)
    failed = runs.create("codex", thread.cwd, "codex", name="failed", session_id=KEY)
    failed.created_at = run.created_at + 1
    failed.reopen()
    failed.save()
    runs.forget_reopening(failed.run_id)
    main(["list", "--all"])
    assert ("first" in capsys.readouterr().out) == (reason == runs.INTERRUPTED)
    main(["list", "--closed"])
    assert ("first" in capsys.readouterr().out) == (reason == runs.EXITED)


@pytest.mark.parametrize("snapshot", ["command", "thread", "both"])
def test_codex_layout_uses_command_alias_once(
    thread, isolated_home, monkeypatch, snapshot
):
    from cc_tty import layout

    registry.SessionRecord("one", str(isolated_home)).save()
    run = _command(thread)
    first = {"command": [run.key], "thread": [KEY], "both": [run.key, KEY]}[snapshot]
    monkeypatch.setattr(
        layout, "snapshots", lambda: [layout.Snapshot(time.time(), [first, ["one"]])]
    )
    opened = []
    terminal = SimpleNamespace(
        available=lambda: True, open_tabs=lambda cmds, target: opened.append(cmds)
    )
    monkeypatch.setattr("cc_tty.terminals.backend", lambda: terminal)
    assert main(["restore", "--target", "new-window"]) == 0
    assert [len(w) for w in opened] == [1, 1]
    (tab,) = [r for r in runs.all_records() if r.kind == "codex"]
    assert tab.run_id in opened[0][0]


def test_command_binding_does_not_overwrite_newer_thread(thread):
    tab = _command(thread)
    runs.bind_command(tab, KEY)
    runs.bind_command(tab, "codex_other")
    assert runs.get(tab.run_id).session_id == KEY


def test_codex_exec_is_an_ordinary_command(thread, capsys):
    run = _command(thread)
    run.terminal_id = "another"
    run.command = "codex --no-daemon exec test"
    run.save()
    main(["restore", "--all", "--dry-run"])
    assert run.command in capsys.readouterr().out


@pytest.mark.parametrize(
    ("command", "suppressed"),
    [
        ("env -- codex --no-daemon -- old-prompt", True),
        ("cd . && codex --no-daemon -- old-prompt", True),
        ("codex --no-daemon 'old prompt' && echo exec", True),
        ("codex --no-daemon --version && sleep 60", False),
        ("codex --no-daemon --help && sleep 60", False),
        ("echo codex --no-daemon", False),
    ],
)
def test_untracked_legacy_command(thread, command, suppressed, capsys):
    run = _command(thread)
    run.command = command
    run.save()
    if not suppressed:
        (registry.sessions_dir() / f"{KEY}.json").unlink()
    main(["restore", "--all", "--dry-run"])
    output = capsys.readouterr()
    assert (command not in output.out) == suppressed
    assert (UUID in output.out) == suppressed
    assert runs.get(run.run_id).session_id is None


@pytest.mark.parametrize("late", [True, False])
def test_hook_binds_command_for_next_restore(thread, monkeypatch, late):
    (registry.sessions_dir() / f"{KEY}.json").unlink()
    run = _command(thread)
    run.pid = os.getpid()
    run.command = "some-wrapper"
    if late:
        run.ended_at = time.time()
        run.end_reason = runs.INTERRUPTED
    run.save()
    monkeypatch.setenv(runs.RUN_ID_ENV, run.run_id)
    monkeypatch.setenv("GHOSTTY_SURFACE_ID", thread.terminal_id)
    monkeypatch.setenv("TERM_PROGRAM", "ghostty")
    monkeypatch.setattr(
        procs, "codex_tui", lambda: (os.getpid(), procs.proc_start(os.getpid()))
    )
    monkeypatch.setattr(procs, "tab_processes", lambda pid: [os.getpid()])
    monkeypatch.setattr(procs, "terminal_of", lambda pid: (123, "456"))
    codex.record(
        {"hook_event_name": "SessionStart", "session_id": UUID, "cwd": thread.cwd}
    )
    assert runs.get(run.run_id).session_id == KEY


@pytest.mark.parametrize(
    "reason", ["nonzero", "cwd", "binary", "success", "signal", "no-owner", "crashed"]
)
def test_failed_codex_launch_preserves_thread(thread, reason, capsys, monkeypatch):
    from cc_tty.commands import exec_run

    run = runs.create(
        "codex", thread.cwd, "codex --no-daemon resume " + UUID, session_id=KEY
    )
    run.reopen()
    run.save()

    def spawn(*args, **kwargs):
        if reason == "binary":
            raise FileNotFoundError("missing codex")
        status = {"signal": -9, "no-owner": -9, "crashed": -9, "success": 0}.get(
            reason, 1
        )
        return SimpleNamespace(wait=lambda: status)

    def chdir(path):
        if reason == "cwd":
            raise FileNotFoundError("missing cwd")

    monkeypatch.setattr(exec_run.signal, "signal", lambda *a: None)
    monkeypatch.setattr(exec_run.os, "chdir", chdir)
    monkeypatch.setattr(exec_run.os, "execvp", lambda *a: None)
    owner = {
        "signal": (os.getpid(), procs.proc_start(os.getpid())),
        "no-owner": None,
    }.get(reason, (DEAD, "123"))
    monkeypatch.setattr(procs, "terminal_of", lambda pid: owner)
    with monkeypatch.context() as m:
        # Keep subprocess.run available to the process lookup via ps on macOS.
        m.setattr(exec_run, "subprocess", SimpleNamespace(Popen=spawn))
        exec_run.run(SimpleNamespace(run_id=run.run_id))
    capsys.readouterr()
    main(["restore", "--all", "--dry-run"])
    assert (UUID in capsys.readouterr().out) == (
        reason not in ("success", "signal", "no-owner")
    )
    if reason in ("signal", "no-owner"):
        main(["restore", KEY, "--dry-run"])
        assert UUID in capsys.readouterr().out
        monkeypatch.setattr(procs, "is_alive", lambda pid, start: False)
        main(["restore", "--all", "--dry-run"])
        assert UUID not in capsys.readouterr().out


def test_interrupted_child_dates_the_whole_crash(thread, isolated_home, capsys):
    registry.SessionRecord(
        "idle",
        str(isolated_home),
        started_at=time.time() - 5000,
        terminal_pid=DEAD,
        terminal_start="abc",
    ).save()
    run = runs.create("codex", thread.cwd, "codex", session_id=KEY)
    run.restored_at = time.time()
    run.pid = DEAD
    run.terminal_pid = DEAD
    run.terminal_start = "abc"
    run.save()
    runs.end(run.run_id, runs.CHILD_SIGNAL)
    main(["restore", "--dry-run"])
    assert "claude --resume idle" in capsys.readouterr().out


def test_dead_terminal_waiting_for_reaping(tmp_path, monkeypatch):
    monkeypatch.setattr(procs, "PROC", tmp_path)
    terminal = tmp_path / "1"
    terminal.mkdir()
    (terminal / "comm").write_text("ghostty")
    (terminal / "stat").write_text("1 (ghostty) Z " + "0 " * 19)
    assert procs._linux_info(1) is None


@pytest.mark.parametrize(
    ("cmd", "local"),
    [
        ("env -u CODEX_HOME codex --no-daemon -- 'old prompt'", True),
        ("env -i --unset=HOME -C /tmp X=1 /bin/codex --no-daemon", True),
        ("env -u codex echo --no-daemon", False),
        ("exec -a task codex --no-daemon", True),
        ("env --chdir=/tmp codex --no-daemon exec test", False),
        ("env -u CODEX_HOME", False),
    ],
)
def test_env_option_operands(thread, capsys, cmd, local):
    test_legacy_recovery_uses_recorded_identity(thread, cmd, local, capsys)


@pytest.mark.parametrize(
    ("cmd", "local"),
    [
        ("cd /work/project\ncodex --no-daemon -- 'old prompt'", True),
        ("printf '%s\\n' ';' codex --no-daemon && tail -f example.log", False),
        ('printf "\\n" "&&" codex --no-daemon', False),
        ("printf '\\n' '\n' codex --no-daemon", False),
        ("echo \\; codex --no-daemon", False),
        ("echo ok # ; codex --no-daemon", False),
        ("echo ok # a comment\ncodex --no-daemon", True),
        ("cd . && codex \\\n--no-daemon", True),
        ("echo foo\\\ncodex --no-daemon", False),
        ("echo 'a;b' && codex --no-daemon", True),
    ],
)
def test_shell_boundaries(thread, capsys, cmd, local):
    test_legacy_recovery_uses_recorded_identity(thread, cmd, local, capsys)


@pytest.mark.parametrize("flag", ["-S", "--split-string ", "--split-string=", "-S "])
@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ("codex --no-daemon old-prompt", True),
        ("-u HOME codex --no-daemon old-prompt", True),
        ("codex --no-daemon exec test", False),
        ("echo codex --no-daemon", False),
    ],
)
def test_env_split_string(thread, capsys, flag, spec, expected):
    test_legacy_recovery_uses_recorded_identity(
        thread, f"env {flag}'{spec}'", expected, capsys
    )


@pytest.mark.parametrize(
    "cmd",
    [
        "env -iS'codex --no-daemon old-prompt'",
        "env --split-string='codex --no-daemon old-prompt'",
        "env --split-str='codex --no-daemon old-prompt'",
        "env -vu HOME codex --no-daemon old-prompt",
        r"env -S 'codex\_--no-daemon\_old-prompt'",
        "env -S 'A-B=1 codex --no-daemon old-prompt'",
        "env -S '-- - codex --no-daemon old-prompt'",
    ],
)
def test_env_preview(thread, cmd, capsys):
    run = _command(thread)
    run.command = cmd
    run.save()
    main(["restore", "--all", "--dry-run"])
    out = capsys.readouterr().out
    assert UUID in out
    assert "old-prompt" not in out
    runs.bind_command(runs.get(run.run_id), KEY)
    (registry.sessions_dir() / f"{KEY}.json").unlink()
    main(["restore", "--all", "--dry-run"])
    res = capsys.readouterr()
    assert "old-prompt" not in res.out
    assert "missing Codex thread record" in res.err


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        ("cat <<'EOF'\ncodex --no-daemon\nEOF\ntail -f example.log", False),
        ('cat <<"END"\n\'\ncodex --no-daemon\nEND\ncodex --no-daemon', True),
        ("cat <<-END\n\tcodex --no-daemon\n\tEND\ntrue", False),
        ("cat <<\\END\ncodex --no-daemon\nEND", False),
        ("cat <<A <<B\n'\nA\ncodex --no-daemon\nB", False),
        ("cat <<A <<B\n'\nA\ncodex --no-daemon\nB\ncodex --no-daemon", True),
        ("cat <<A; codex --no-daemon\nold\nA", True),
        (
            "echo ready;# don't skip the next line\ncodex --no-daemon -- 'old prompt'",
            True,
        ),
        ("true &&# don't skip\ncodex --no-daemon", True),
        ("echo ok;# codex --no-daemon\nsleep 30", False),
        ("printf '%s' '# ; codex --no-daemon'", False),
        ("echo foo#bar; codex --no-daemon", True),
        ("cat <<<hello\ncodex --no-daemon", True),
        ("echo '<<END'\ncodex --no-daemon\nEND", True),
    ],
)
def test_comments_and_here_documents(thread, capsys, cmd, expected):
    test_legacy_recovery_uses_recorded_identity(thread, cmd, expected, capsys)


@pytest.mark.parametrize(
    ("cmd", "launch"),
    [
        ("cat <<EOF\nprefix\\\nEOF\ncodex --no-daemon\nEOF\ntail example.log", False),
        ("cat <<'EOF'\nprefix\\\nEOF\ncodex --no-daemon", True),
        ("echo $((1 << 2))\ncodex --no-daemon old-prompt", True),
        ("echo ready\\;#tag; codex --no-daemon old-prompt", True),
        ('cat <<"\\$"\nhello\n$\ncodex --no-daemon old-prompt', True),
        ("env -S 'A=x#y codex --no-daemon old-prompt'", True),
    ],
)
def test_legacy_recovery_uses_recorded_identity(thread, cmd, launch, capsys):
    run = _command(thread)
    run.command = cmd
    run.save()
    if not launch:
        (registry.sessions_dir() / f"{KEY}.json").unlink()
    main(["restore", "--all", "--dry-run"])
    out = capsys.readouterr().out
    assert (cmd in out) != launch
    assert (UUID in out) == launch


def test_command_alias_selects_thread_and_respects_close(thread, capsys):
    run = _command(thread)
    runs.bind_command(run, KEY)
    main(["restore", run.key, "--dry-run"])
    out = capsys.readouterr().out
    assert UUID in out
    assert "-- old" not in out
    runs.mark_closed(run)
    main(["restore", "--all", "--dry-run"])
    assert UUID not in capsys.readouterr().out
    main(["restore", "--closed", "--dry-run"])
    assert UUID in capsys.readouterr().out


@pytest.mark.parametrize("order", ["single", "old-first", "old-last", "legacy"])
def test_current_command_close_and_alias(thread, capsys, monkeypatch, order):
    run = _command(thread)
    if order != "legacy":
        runs.bind_command(run, KEY)
    runs.mark_closed(run)
    tabs = [runs.get(run.run_id)]
    if order.startswith("old"):
        other = _command(thread)
        other.session_id = KEY
        other.terminal_id = "0xdead"
        tabs.insert(0 if order == "old-first" else 1, other)
    monkeypatch.setattr(runs, "all_records", lambda: tabs)
    main(["restore", "--all", "--dry-run"])
    assert UUID not in capsys.readouterr().out
    main(["restore", "--closed", run.key, "--dry-run"])
    assert UUID in capsys.readouterr().out


@pytest.mark.parametrize(
    "reason",
    ["different-thread", "ambiguous", "different-surface", "pid", "start", "later"],
)
def test_unrelated_close_never_closes_thread(thread, capsys, reason):
    run = _command(thread)
    if reason == "different-thread":
        runs.bind_command(run, "codex_other")
    elif reason in ("pid", "start", "later"):
        if reason == "pid":
            run.terminal_pid = DEAD + 1
        elif reason == "start":
            run.terminal_start = "another"
        else:
            run.created_at = thread.started_at + 1
        run.save()
    elif reason == "different-surface":
        run.terminal_id = "0xdead"
        run.save()
    else:
        _command(thread)
    runs.mark_closed(run)
    main(["restore", "--all", "--dry-run"])
    assert UUID in capsys.readouterr().out


@pytest.mark.parametrize("missing", ["pid", "start", "both"])
@pytest.mark.parametrize(
    "cmd",
    [
        "codex --no-daemon old-prompt",
        "env -u EXAMPLE codex --no-daemon old-prompt",
        "echo $((1 << 2))\ncodex --no-daemon old-prompt",
        "env -S 'A=x#y codex --no-daemon old-prompt'",
        "echo ready\\;#tag; codex --no-daemon old-prompt",
        'cat <<"\\$"\nhello\n$\ncodex --no-daemon old-prompt',
    ],
)
def test_partial_launcher_identity(thread, capsys, missing, cmd):
    tab = _command(thread)
    tab.command = cmd
    if missing != "start":
        tab.terminal_pid = None
    if missing != "pid":
        tab.terminal_start = None
    tab.save()
    main(["restore", "--all", "--dry-run"])
    result = capsys.readouterr()
    assert UUID in result.out
    assert "old-prompt" not in result.out + result.err
    assert tab.key in result.err
    assert runs.get(tab.run_id).session_id is None


@pytest.mark.parametrize(
    "case", ["surface", "pid", "start", "before", "after", "absent", "shell"]
)
def test_partial_launcher_identity_separation(thread, capsys, case):
    tab = _command(thread)
    tab.terminal_pid = None
    if case == "surface":
        tab.terminal_id = "0xdead"
    elif case == "pid":
        tab.terminal_pid = DEAD + 1
        tab.terminal_start = None
    elif case == "start":
        tab.terminal_start = "another"
    elif case == "before":
        tab.ended_at = thread.started_at - 1
        tab.end_reason = runs.INTERRUPTED
    elif case == "after":
        tab.created_at = thread.started_at + 1
    elif case == "absent":
        (registry.sessions_dir() / f"{KEY}.json").unlink()
    else:
        tab.command = "tail example.log"
    tab.save()
    main(["restore", "--all", "--dry-run"])
    out = capsys.readouterr().out
    if case == "shell":
        assert tab.command not in out
        main(["restore", tab.key, "--dry-run"])
        out = capsys.readouterr().out
    assert tab.command in out


@pytest.mark.parametrize(
    "cmd",
    [
        "echo $((1 << 2))\nco'dex' --no-daemon old-prompt",
        "env -S 'A=x#y codex --no-\"daemon\" old-prompt'",
        "echo ready\\;#tag; code\\\nx --no-daemon old-prompt",
        'cat <<"\\$"\nhello\n$\nco"dex" --no-daemon old-prompt',
        "cat <<EOF\ncodex --no-daemon\nEOF\ntail example.log",
        "echo codex --no-daemon && tail -f example.log",
        "env -u codex echo --no-daemon",
    ],
)
@pytest.mark.parametrize("missing", ["tab", "thread", "both"])
def test_uncertain_command_needs_exact_key(thread, cmd, missing, capsys):
    tab = _command(thread)
    tab.command = cmd
    if missing != "thread":
        tab.terminal_pid = None
    if missing != "tab":
        thread.terminal_start = None
        thread.save()
    tab.save()
    main(["restore", "--all", "--dry-run"])
    result = capsys.readouterr()
    assert cmd not in result.out
    assert tab.key in result.err
    main(["restore", tab.key[:-1], "--dry-run"])
    assert cmd not in capsys.readouterr().out
    main(["restore", tab.key, "--dry-run"])
    assert cmd in capsys.readouterr().out
    runs.mark_closed(tab)
    main(["restore", "--closed", tab.key, "--dry-run"])
    result = capsys.readouterr()
    assert cmd in result.out
    assert UUID not in result.out
    assert runs.get(tab.run_id).session_id is None


@pytest.mark.parametrize("reason", ["expired", "failed", "same-surface"])
def test_uncertain_command_stays_manual(thread, reason, capsys, monkeypatch):
    tab = _command(thread)
    tab.terminal_pid = None
    tab.end_reason = runs.INTERRUPTED
    tab.ended_at = time.time()
    tab.save()
    if reason in ("failed", "same-surface"):
        monkeypatch.setenv(
            "GHOSTTY_SURFACE_ID",
            thread.terminal_id if reason == "same-surface" else "0xdead",
        )
        monkeypatch.setenv("TERM_PROGRAM", "ghostty")
        monkeypatch.setattr(
            procs, "codex_tui", lambda: (os.getpid(), procs.proc_start(os.getpid()))
        )
        monkeypatch.setattr(procs, "terminal_of", lambda pid: (DEAD, "123"))
        codex.record(
            {
                "hook_event_name": "SessionStart",
                "session_id": UUID,
                "cwd": thread.cwd,
                "source": "resume",
            }
        )
    if reason != "same-surface":
        terminal = SimpleNamespace(available=lambda: True, open_tabs=lambda *args: None)
        monkeypatch.setattr("cc_tty.terminals.backend", lambda: terminal)
        assert main(["restore", tab.key, "--target", "new-window"]) == 0
        if reason == "failed":
            runs.forget_reopening(tab.run_id)
        else:
            monkeypatch.setattr(runs, "RESTORE_START_SECONDS", 0)
    capsys.readouterr()
    main(["restore", "--all", "--dry-run"])
    assert tab.command not in capsys.readouterr().out
    main(["restore", tab.key, "--dry-run"])
    assert tab.command in capsys.readouterr().out


@pytest.mark.parametrize("missing", ["pid", "start", "both", "thread"])
@pytest.mark.parametrize("bound", [True, False])
def test_possible_command_close(thread, missing, bound, capsys):
    tab = _command(thread)
    if missing in ("pid", "both"):
        tab.terminal_pid = None
    if missing in ("start", "both"):
        tab.terminal_start = None
    if missing == "thread":
        thread.terminal_start = None
        thread.save()
    if bound:
        tab.session_id = KEY
    tab.save()
    runs.mark_closed(tab)
    main(["restore", "--all", "--dry-run"])
    assert UUID not in capsys.readouterr().out
    main(["restore", "--closed", "--all", "--dry-run"])
    result = capsys.readouterr()
    assert UUID in result.out
    assert tab.command not in result.out
    if not bound:
        assert f"--closed --dry-run {tab.key}" in result.err
        assert runs.get(tab.run_id).session_id is None
    assert registry.get(KEY).end_reason is None
    if bound:
        main(["restore", "--closed", tab.key, "--dry-run"])
        assert UUID in capsys.readouterr().out


def test_mixed_command_identity_respects_bound_close(thread, capsys):
    _command(thread)
    tab = _command(thread)
    tab.terminal_pid = None
    tab.session_id = KEY
    tab.save()
    runs.mark_closed(tab)
    main(["restore", "--all", "--dry-run"])
    assert UUID not in capsys.readouterr().out
    main(["restore", "--closed", tab.key, "--dry-run"])
    assert UUID in capsys.readouterr().out


def test_reopening_uncertain_closed_command_keeps_evidence(thread, monkeypatch, capsys):
    tab = _command(thread)
    tab.terminal_pid = None
    tab.save()
    runs.mark_closed(tab)
    terminal = SimpleNamespace(available=lambda: True, open_tabs=lambda *args: None)
    monkeypatch.setattr("cc_tty.terminals.backend", lambda: terminal)
    assert main(["restore", "--closed", tab.key, "--target", "new-window"]) == 0
    monkeypatch.setattr(runs, "RESTORE_START_SECONDS", 0)
    capsys.readouterr()
    main(["restore", "--all", "--dry-run"])
    assert UUID not in capsys.readouterr().out
    main(["restore", "--closed", "--all", "--dry-run"])
    assert UUID in capsys.readouterr().out


@pytest.mark.parametrize("partial", [False, True])
@pytest.mark.parametrize("live", [False, True])
def test_thread_liveness_before_close(thread, partial, live, capsys, monkeypatch):
    monkeypatch.setattr(codex, "live", list)
    if live:
        thread.claude_pid = os.getpid()
        thread.proc_start = procs.proc_start(os.getpid())
        thread.save()
    tab = _command(thread)
    if partial:
        tab.terminal_pid = None
        tab.save()
    runs.mark_closed(tab)
    main(["restore", "--closed", "--all", "--dry-run"])
    assert (UUID in capsys.readouterr().out) != live


@pytest.mark.parametrize("order", ["weak-first", "strong-first"])
@pytest.mark.parametrize("binding", ["none", "host", "both"])
def test_host_priority(thread, capsys, monkeypatch, binding, order):
    host = _command(thread)
    weaker = _command(thread)
    weaker.terminal_pid = weaker.terminal_start = None
    if binding != "none":
        host.session_id = KEY
    if binding == "both":
        weaker.session_id = KEY
    host.save()
    weaker.save()
    runs.mark_closed(weaker)
    tabs = [host, weaker] if order == "strong-first" else [weaker, host]
    monkeypatch.setattr(runs, "all_records", lambda: tabs)
    main(["restore", host.key, "--dry-run"])
    assert UUID in capsys.readouterr().out
    main(["restore", "--closed", "--all", "--dry-run"])
    assert UUID not in capsys.readouterr().out


@pytest.mark.parametrize("stage", ["waiting", "running", "failed"])
def test_manual_reopen_is_single(thread, monkeypatch, capsys, stage):
    tab = _command(thread)
    tab.terminal_pid = None
    tab.save()
    runs.mark_closed(tab)
    opened = []
    terminal = SimpleNamespace(
        available=lambda: True, open_tabs=lambda cmds, target: opened.extend(cmds)
    )
    monkeypatch.setattr("cc_tty.terminals.backend", lambda: terminal)
    args = ["restore", "--closed", tab.key, "--target", "new-window"]
    assert main(args) == 0
    assert len(opened) == 1
    (pending,) = [r for r in runs.all_records() if r.awaited]
    if stage == "running":
        pending.pid = os.getpid()
        pending.proc_start = procs.proc_start(os.getpid())
        pending.terminal_id = "0x1234"
        pending.ended_at = pending.end_reason = None
        pending.save()
    elif stage == "failed":
        runs.forget_reopening(pending.run_id)
    main(args)
    assert len(opened) == (2 if stage == "failed" else 1)
    capsys.readouterr()
    main(["restore", "--all", "--dry-run"])
    assert UUID not in capsys.readouterr().out
    main(["restore", "--closed", "--all", "--dry-run"])
    assert UUID in capsys.readouterr().out


def test_command_retry_preserves_resumed_thread(thread):
    from dataclasses import replace

    closed = replace(thread, end_reason=registry.CLOSED, ended_at=time.time())
    newer = replace(thread, started_at=thread.started_at + 1, terminal_id="0xbeef")
    newer.save()
    registry.keep_close(thread, closed)
    assert registry.get(KEY) == newer


@pytest.mark.parametrize("closed_count", [0, 1, 2])
@pytest.mark.parametrize("complete", [True, False])
def test_tied_bindings(thread, closed_count, complete):
    from cc_tty import restore

    for index in range(2):
        tab = _command(thread)
        tab.session_id = KEY
        if not complete:
            tab.terminal_pid = None
        tab.save()
        if index < closed_count:
            runs.mark_closed(tab)
    weaker = _command(thread)
    weaker.terminal_start = None
    weaker.save()
    runs.mark_closed(weaker)
    assert restore.from_registry(0, closed=not closed_count) == []
    (candidate,) = restore.from_registry(0, closed=bool(closed_count))
    assert candidate.session_id == KEY
    assert candidate.run_id is None


@pytest.mark.parametrize("missing", ["pid", "start"])
@pytest.mark.parametrize("closed", [True, False])
@pytest.mark.parametrize("failure", ["error", "expired"])
def test_failed_retry_keeps_process_evidence(
    thread, monkeypatch, missing, closed, failure
):
    from dataclasses import replace

    from cc_tty import restore, terminals

    other = replace(
        thread, session_id="codex_other", terminal_start="987", terminal_pid=DEAD + 1
    )
    other.save()
    tab = _command(thread)
    if missing == "pid":
        tab.terminal_pid = None
    else:
        tab.terminal_start = None
    tab.end_reason = registry.CLOSED if closed else runs.INTERRUPTED
    tab.ended_at = time.time()
    tab.save()

    def launch(*args):
        if failure == "error":
            raise terminals.Error("test failure")

    terminal = SimpleNamespace(available=lambda: True, open_tabs=launch)
    monkeypatch.setattr("cc_tty.terminals.backend", lambda: terminal)
    flags = ["--closed"] if closed else []
    assert main(["restore", *flags, tab.key, "--target", "new-window"]) == (
        1 if failure == "error" else 0
    )
    monkeypatch.setattr(runs, "RESTORE_START_SECONDS", 0)
    assert other.session_id in {c.session_id for c in restore.from_registry(0)}
    assert other.session_id not in {
        c.session_id for c in restore.from_registry(0, closed=True)
    }
    assert not runs.codex_overlap(runs.get(tab.run_id), other)


@pytest.mark.parametrize("failure", ["error", "expired"])
@pytest.mark.parametrize("identified", [True, False])
def test_command_retry_preserves_claude_surface(
    isolated_home, monkeypatch, failure, identified
):
    from cc_tty import terminals

    session = registry.SessionRecord(
        "claude-thread", str(isolated_home), terminal_id="0xab", terminal="ghostty"
    )
    session.save()
    tab = runs.create("command", isolated_home, "claude --resume claude-thread")
    tab.terminal_id = session.terminal_id
    if identified:
        tab.terminal_pid, tab.terminal_start = DEAD, "123"
    tab.pid = DEAD
    tab.save()
    attempts = []

    def launch(commands, target):
        attempts.append(len(commands))
        if failure == "error" and len(attempts) == 1:
            raise terminals.Error("test failure")

    terminal = SimpleNamespace(available=lambda: True, open_tabs=launch)
    monkeypatch.setattr("cc_tty.terminals.backend", lambda: terminal)
    args = ["restore", "--all", "--target", "new-window"]
    assert main(args) == (1 if failure == "error" else 0)
    monkeypatch.setattr(runs, "RESTORE_START_SECONDS", 0)
    assert main(args) == 0
    assert attempts == [1, 1]


@pytest.mark.parametrize("failure", ["error", "expired"])
@pytest.mark.parametrize("alive", [True, False])
def test_command_retry_after_lost_launcher(isolated_home, monkeypatch, failure, alive):
    from cc_tty import terminals

    tab = runs.create("command", isolated_home, "watch -n 1 date")
    tab.terminal_id = "0xab"
    tab.terminal_pid = os.getpid() if alive else DEAD
    tab.terminal_start = procs.proc_start(os.getpid()) if alive else "123"
    tab.pid = DEAD
    tab.save()
    attempts = []

    def launch(commands, target):
        attempts.append(len(commands))
        if failure == "error" and len(attempts) == 1:
            raise terminals.Error("test failure")

    terminal = SimpleNamespace(available=lambda: True, open_tabs=launch)
    monkeypatch.setattr("cc_tty.terminals.backend", lambda: terminal)
    args = ["restore", "--all", "--target", "new-window"]
    assert main(args) == (1 if failure == "error" else 0)
    monkeypatch.setattr(runs, "RESTORE_START_SECONDS", 0)
    assert main(args) == 0
    assert attempts == [1, 1]
