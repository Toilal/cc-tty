from __future__ import annotations

import argparse
import io
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from cc_tty import layout, registry, runs, selfcmd, state
from cc_tty.cli import build_parser, main
from tests.conftest import real_snapshot_soon, write_transcript
from tests.modes import open_to_others, umask

DEAD_PID = 2**22 + 1


def _run_hook(
    monkeypatch: pytest.MonkeyPatch, event: str, payload: dict[str, str]
) -> int:
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    return main(["hook", event])


def test_hook_never_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("not json"))

    assert main(["hook", "session-start"]) == 0


def test_hooks_then_restore_dry_run(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    isolated_home: Path,
) -> None:
    repo = isolated_home / "repo"
    repo.mkdir()
    write_transcript(isolated_home / ".claude", "s1", str(repo), title="api")
    monkeypatch.setenv("CLAUDE_PID", str(DEAD_PID))
    snapshots: list[float] = []
    monkeypatch.setattr(
        layout, "snapshot_soon", lambda interval: snapshots.append(interval)
    )
    _run_hook(monkeypatch, "session-start", {"session_id": "s1", "cwd": str(repo)})
    _run_hook(monkeypatch, "session-end", {"session_id": "s1", "reason": "other"})

    assert len(snapshots) == 1

    assert main(["list"]) == 0
    assert "s1" in capsys.readouterr().out

    assert main(["restore", "--dry-run"]) == 0
    assert "claude --resume s1" in capsys.readouterr().out


def test_what_the_hooks_write_is_for_its_owner_only_whatever_the_umask(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> None:
    monkeypatch.setenv("CLAUDE_PID", str(DEAD_PID))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(isolated_home / "work"))
    monkeypatch.setattr(layout, "snapshot_soon", real_snapshot_soon)
    started: list[tuple[str, ...]] = []
    monkeypatch.setattr(selfcmd, "detached", lambda *args: started.append(args))
    root = state.state_dir()

    with umask(0o002):
        _run_hook(monkeypatch, "session-start", {"session_id": "s1", "cwd": "/repo"})
        _run_hook(monkeypatch, "stop", {"session_id": "s1", "cwd": "/repo"})
        _run_hook(monkeypatch, "session-end", {"session_id": "s1", "reason": "other"})

    assert started == [("tidy", "--prune"), ("snapshot",)]
    assert open_to_others(root) == {}
    written = {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()}
    assert {
        "sessions/s1.json",
        "config-dirs.json",
        "layout.stamp",
        "settle.stamp",
    } <= written


def test_the_hooks_tidy_the_records_in_the_background_once_a_minute(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CLAUDE_PID", str(DEAD_PID))
    started: list[tuple[str, ...]] = []
    monkeypatch.setattr(selfcmd, "detached", lambda *args: started.append(args))
    stamp = state.state_dir() / "settle.stamp"

    for session_id in ("s1", "s2"):
        _run_hook(
            monkeypatch, "session-start", {"session_id": session_id, "cwd": "/repo"}
        )
    _run_hook(monkeypatch, "stop", {"session_id": "s1", "cwd": "/repo"})
    assert started == [("tidy", "--prune")]

    a_minute_ago = time.time() - 61
    os.utime(stamp, (a_minute_ago, a_minute_ago))
    _run_hook(monkeypatch, "stop", {"session_id": "s1", "cwd": "/repo"})
    assert started == [("tidy", "--prune"), ("tidy",)]


@pytest.mark.spawns
@pytest.mark.parametrize("event", ["session-start", "stop", "session-end"])
def test_a_hook_imports_neither_the_watcher_nor_what_tidies(event: str) -> None:
    code = (
        "import sys; from cc_tty.cli import main; from cc_tty.waiting import lock; "
        "lock.is_watching = lambda: True; "
        "from cc_tty import selfcmd; selfcmd.detached = lambda *args: None; "
        f"main(['hook', {event!r}]); print(*sys.modules)"
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        env={**os.environ, "PYTHONPATH": str(selfcmd.SRC)},
        input=json.dumps({"session_id": "s1", "cwd": "/repo"}),
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert done.returncode == 0, done.stderr
    assert done.stderr == ""
    loaded = set(done.stdout.split())
    assert "cc_tty.registry" in loaded
    assert not loaded & {"cc_tty.waiting.watcher", "cc_tty.restore", "cc_tty.layout"}


def test_restore_skips_sessions_whose_directory_is_gone(
    capsys: pytest.CaptureFixture[str],
) -> None:
    registry.SessionRecord(
        session_id="gone",
        cwd="/nonexistent/worktree",
        claude_pid=DEAD_PID,
        ended_at=time.time(),
        end_reason="other",
    ).save()

    assert main(["restore", "--target", "print"]) == 0

    captured = capsys.readouterr()
    assert "skipped gone" in captured.err
    assert "No interrupted session to restore." in captured.out


def _interrupted(home: Path, session_id: str, title: str, ago: float) -> Path:
    repo = home / title
    (repo / ".git").mkdir(parents=True)
    write_transcript(home / ".claude", session_id, str(repo), title=title)
    registry.SessionRecord(
        session_id=session_id,
        cwd=str(repo),
        claude_pid=DEAD_PID,
        ended_at=time.time() - ago,
        end_reason="other",
    ).save()
    return repo


def test_restore_by_name_reaches_past_the_last_batch(
    capsys: pytest.CaptureFixture[str], isolated_home: Path
) -> None:
    _interrupted(isolated_home, "s-api", "api", 3600)
    _interrupted(isolated_home, "s-web", "web", 10)

    assert main(["restore", "api", "--target", "print"]) == 0
    printed = capsys.readouterr().out
    assert "--resume s-api" in printed
    assert "s-web" not in printed

    assert main(["list", "api", "--no-summary"]) == 0
    listed = capsys.readouterr().out.splitlines()
    assert len(listed) == 1
    assert "s-api" in listed[0]


def test_list_repo_keeps_that_repository_s_last_batch(
    capsys: pytest.CaptureFixture[str], isolated_home: Path
) -> None:
    api = _interrupted(isolated_home, "s-api", "api", 3600)
    _interrupted(isolated_home, "s-web", "web", 10)

    assert main(["list", "--repo", str(api), "--json"]) == 0

    listed = json.loads(capsys.readouterr().out)
    assert [c["session_id"] for c in listed] == ["s-api"]


def test_list_repo_with_all_keeps_every_batch_of_that_repository(
    capsys: pytest.CaptureFixture[str], isolated_home: Path
) -> None:
    api = _interrupted(isolated_home, "s-api-old", "api", 3600)
    write_transcript(isolated_home / ".claude", "s-api-new", str(api), title="api2")
    registry.SessionRecord(
        session_id="s-api-new",
        cwd=str(api),
        claude_pid=DEAD_PID,
        ended_at=time.time() - 10,
        end_reason="other",
    ).save()
    _interrupted(isolated_home, "s-web", "web", 10)

    assert main(["list", "--repo", str(api), "--all", "--json"]) == 0

    listed = json.loads(capsys.readouterr().out)
    assert sorted(c["session_id"] for c in listed) == ["s-api-new", "s-api-old"]


def test_an_unknown_name_reopens_nothing(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    isolated_home: Path,
) -> None:
    _interrupted(isolated_home, "s-api", "api", 10)
    monkeypatch.setattr(
        "cc_tty.terminals.backend", lambda: pytest.fail("Ghostty reached")
    )

    assert main(["restore", "api", "nope"]) == 1

    assert capsys.readouterr().err.strip() == (
        "cc-tty: no interrupted session named or with id 'nope' in the last "
        "24 hours (try --since, --closed or --scan)"
    )
    assert runs.all_records() == []


def test_session_names_stand_together() -> None:
    with pytest.raises(SystemExit) as refused:
        main(["restore", "a", "--since", "72", "b"])

    assert refused.value.code == 2


def test_list_json(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    registry.SessionRecord(
        session_id="s1", cwd="/repo", ended_at=time.time(), end_reason="other"
    ).save()

    assert main(["list", "--json"]) == 0

    assert [c["session_id"] for c in json.loads(capsys.readouterr().out)] == ["s1"]


def test_list_json_carries_no_more_of_a_prompt_or_a_reply_than_the_summary_shows(
    capsys: pytest.CaptureFixture[str], isolated_home: Path
) -> None:
    prompt = "fix the login test\n" + "and tell me why it failed " * 40
    reply = "The fixture was stale.\n\n" + "It read last year's session. " * 40
    transcript = write_transcript(isolated_home / ".claude", "s1", "/repo")
    entries = [
        {"type": "user", "cwd": "/repo", "message": {"content": prompt}},
        {
            "type": "assistant",
            "message": {"content": [{"type": "text", "text": reply}]},
        },
    ]
    transcript.write_text("".join(json.dumps(entry) + "\n" for entry in entries))
    registry.SessionRecord(
        session_id="s1", cwd="/repo", ended_at=time.time(), end_reason="other"
    ).save()

    assert main(["list", "--summary"]) == 0
    shown = dict(
        line.strip().split(": ", 1)
        for line in capsys.readouterr().out.splitlines()
        if line.startswith("    ")
    )
    assert main(["list", "--summary", "--json"]) == 0
    (listed,) = json.loads(capsys.readouterr().out)

    assert listed["summary"]["last_prompt"] == shown["asked"]
    assert listed["summary"]["last_reply"] == shown["replied"]
    assert len(shown["asked"]) < len(" ".join(prompt.split()))
    assert len(shown["replied"]) < len(" ".join(reply.split()))


def test_list_json_of_a_tab_without_a_conversation_has_no_prompt(
    capsys: pytest.CaptureFixture[str],
) -> None:
    registry.SessionRecord(
        session_id="s1", cwd="/repo", ended_at=time.time(), end_reason="other"
    ).save()

    assert main(["list", "--summary", "--json"]) == 0

    (listed,) = json.loads(capsys.readouterr().out)
    assert listed["summary"]["last_prompt"] is None
    assert listed["summary"]["last_reply"] is None


def test_open_tab_dry_run(
    capsys: pytest.CaptureFixture[str], isolated_home: Path
) -> None:
    repo = isolated_home / "other repo"
    repo.mkdir()

    assert main(["open-tab", str(repo), "--prompt", "fix it's bug", "--dry-run"]) == 0

    out = capsys.readouterr().out.strip()
    assert out == f"cd '{repo}' && claude --name 'other repo' -- 'fix it'\"'\"'s bug'"


def test_open_tab_run_dry_run(
    capsys: pytest.CaptureFixture[str], isolated_home: Path
) -> None:
    repo = isolated_home / "api"
    repo.mkdir()

    assert main(["open-tab", str(repo), "--run", "npm run dev", "--dry-run"]) == 0

    assert capsys.readouterr().out.strip() == f"cd {repo} && npm run dev"
    assert runs.all_records() == []


def test_open_tab_refuses_run_with_prompt(isolated_home: Path) -> None:
    with pytest.raises(SystemExit):
        main(["open-tab", ".", "--run", "make", "--prompt", "hi"])


def test_open_tab_rejects_missing_directory(isolated_home: Path) -> None:
    assert main(["open-tab", str(isolated_home / "nope"), "--dry-run"]) == 1


def test_closed_and_scan_exclude_each_other(isolated_home: Path) -> None:
    with pytest.raises(SystemExit):
        main(["list", "--closed", "--scan"])


USER_COMMANDS = [
    "codex",
    "ps",
    "focus",
    "waiting",
    "next",
    "close",
    "open-tab",
    "open-tabs",
    "split",
    "list",
    "restore",
    "doctor",
    "setup",
    "codex-shell",
]
INTERNAL_COMMANDS = {
    "roots": ["/work/api"],
    "route": ["/work/api"],
    "address": ["api-id"],
    "start-turn": ["codex-id", "--prompt=fix"],
    "hook": ["stop"],
    "signal": ["working", "--session", "s1"],
    "watch": [],
    "auto-name": ["--directory", "/work/api"],
    "statusline": [],
    "focus-id": ["session", "101"],
    "exec-run": ["r1"],
    "settle": [],
    "tidy": ["--prune"],
    "snapshot": ["--show"],
}
INTERNAL_WAITING_ACTIONS = {
    "cancel": ["the user typed"],
    "id": ["s1"],
    "where": [],
    "start": ["--order", "tabs"],
    "to": ["s1", "--from", "s2", "--answer"],
}


@pytest.fixture
def plain_help(monkeypatch: pytest.MonkeyPatch) -> None:
    """argparse colours its help from Python 3.14 on, where the environment asks."""
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("PYTHON_COLORS", raising=False)


@pytest.mark.usefixtures("plain_help")
def test_help_lists_the_commands_meant_for_users_only(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        main(["--help"])

    listed = re.findall(r"^    ([a-z][a-z-]*)\b", capsys.readouterr().out, flags=re.M)
    assert listed == USER_COMMANDS


def test_every_command_is_either_listed_by_help_or_known_as_internal() -> None:
    parser = build_parser()
    sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))

    assert sorted(sub.choices) == sorted([*USER_COMMANDS, *INTERNAL_COMMANDS])


@pytest.mark.usefixtures("plain_help")
@pytest.mark.parametrize("name", sorted(INTERNAL_COMMANDS))
def test_an_internal_command_still_runs_and_has_its_own_help(
    name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    args = build_parser().parse_args([name, *INTERNAL_COMMANDS[name]])
    assert args.handler == f"cc_tty.commands.{name.replace('-', '_')}:run"

    with pytest.raises(SystemExit) as shown:
        main([name, "--help"])

    assert shown.value.code == 0
    assert f"usage: cc-tty {name} " in capsys.readouterr().out


@pytest.mark.usefixtures("plain_help")
def test_waiting_help_shows_the_actions_meant_for_users_only(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        main(["waiting", "--help"])

    shown = capsys.readouterr().out
    assert "{status,pause,resume,back,forward,log,reload}" in shown
    assert re.findall(r"--(?:order|answer|from)\b|cancel|start:", shown) == []


@pytest.mark.parametrize("action", sorted(INTERNAL_WAITING_ACTIONS))
def test_an_internal_waiting_action_still_parses(action: str) -> None:
    args = build_parser().parse_args(
        ["waiting", action, *INTERNAL_WAITING_ACTIONS[action]]
    )

    assert args.action == action
    assert args.handler == "cc_tty.commands.waiting:run"
