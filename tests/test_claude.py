from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from cc_tty import claude, procs
from tests.conftest import FakePs


def test_a_transcript_title_reads_only_what_was_added(tmp_path: Path) -> None:
    path = tmp_path / "s.jsonl"
    path.write_text(
        '{"type":"user","message":"hi"}\n{"type":"ai-title","aiTitle":"First"}\n'
    )
    assert claude.transcript_title(path) == "First"

    with path.open("a") as transcript:
        transcript.write('{"type":"custom-title","customTitle":"Mine"}\n')
        transcript.write('{"type":"ai-title","aiTitle":"Later"')
    assert claude.transcript_title(path) == "Mine"
    assert claude._titles[path][2] == "First"

    with path.open("a") as transcript:
        transcript.write("}\n")
    assert claude.transcript_title(path) == "Mine"
    assert claude._titles[path][2] == "Later"


def _entry(
    config_dir: Path, session_id: str, pid: int, written_at: float, start: str
) -> None:
    sessions = config_dir / "sessions"
    sessions.mkdir(parents=True, exist_ok=True)
    path = sessions / f"{session_id}.json"
    entry = {"pid": pid, "sessionId": session_id, "procStart": start}
    path.write_text(json.dumps(entry))
    os.utime(path, (written_at, written_at))


def test_off_linux_a_process_younger_than_its_entry_did_not_write_it(
    fake_ps: FakePs, isolated_home: Path
) -> None:
    config = isolated_home / ".claude"
    an_hour_ago = time.time() - 3600
    fake_ps.processes[10] = (1, "00:03", "/bin/sleep")
    fake_ps.processes[11] = (1, "01:00:05", "/usr/local/bin/claude")
    fake_ps.processes[12] = (1, "later", "/usr/local/bin/claude")
    for name, pid in (("younger", 10), ("older", 11), ("unreadable", 12), ("gone", 13)):
        _entry(config, name, pid, an_hour_ago, "12345")

    live = claude.live_sessions([None])

    assert [s.session_id for s in live] == ["older"]
    assert len(fake_ps.calls) == 4


def test_on_linux_the_start_time_tells_a_reused_pid(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(procs, "LINUX", True)
    monkeypatch.setattr(
        procs,
        "_linux_info",
        {10: procs.ProcInfo(parent=1, comm="claude", start="777")}.get,
    )
    monkeypatch.setattr(procs, "_run_ps", lambda *args: pytest.fail("ps"))
    config = isolated_home / ".claude"
    _entry(config, "same", 10, time.time(), "777")
    _entry(config, "other", 10, time.time(), "778")

    assert [s.session_id for s in claude.live_sessions([None])] == ["same"]


def test_a_live_entry_that_is_no_object_is_skipped(isolated_home: Path) -> None:
    sessions = isolated_home / ".claude" / "sessions"
    sessions.mkdir(parents=True)
    (sessions / "1.json").write_text('["a", "list"]')
    (sessions / "2.json").write_text('"a string"')
    (sessions / "3.json").write_text(json.dumps({"pid": "12", "sessionId": ["s"]}))
    entry = {"pid": os.getpid(), "sessionId": "s1", "cwd": "/work/api"}
    (sessions / "4.json").write_text(json.dumps(entry))

    assert [s.session_id for s in claude.live_sessions([None])] == ["s1"]


@pytest.mark.parametrize(
    ("bridge", "on"),
    [
        ("session_01abc", True),
        (None, False),
        ("", False),
        (12, False),
        ("absent", False),
    ],
)
def test_remote_control_is_on_while_the_entry_names_its_bridge(
    isolated_home: Path, bridge: object, on: bool
) -> None:
    sessions = isolated_home / ".claude" / "sessions"
    sessions.mkdir(parents=True)
    entry: dict[str, object] = {"pid": os.getpid(), "sessionId": "s1", "cwd": "/w"}
    if bridge != "absent":
        entry["bridgeSessionId"] = bridge
    (sessions / "1.json").write_text(json.dumps(entry))

    (found,) = claude.live_sessions([None])

    assert found.remote_control is on


def test_a_transcript_line_that_is_no_object_is_skipped(tmp_path: Path) -> None:
    path = tmp_path / "s1.jsonl"
    lines = [
        '["a", "list"]',
        '"a string"',
        "12",
        json.dumps({"type": "user", "cwd": "/work/api", "message": "a string"}),
        json.dumps({"type": "user", "message": {"content": "Fix the tests"}}),
        json.dumps({"type": "custom-title", "customTitle": "api"}),
    ]
    path.write_text("\n".join(lines) + "\n")

    info = claude.read_transcript(path)

    assert (info.cwd, info.title, info.interactive) == ("/work/api", "api", True)
    assert claude.transcript_title(path) == "api"
    assert claude.read_activity(path).last_prompt == "Fix the tests"


def test_an_account_file_that_is_no_object_names_no_account(
    isolated_home: Path,
) -> None:
    (isolated_home / ".claude.json").write_text('["a", "list"]')
    work = isolated_home / "work"
    work.mkdir()
    (work / ".claude.json").write_text(json.dumps({"oauthAccount": "a string"}))

    assert claude.account_email(None) is None
    assert claude.account_email(str(work)) is None


def test_a_session_has_taken_a_prompt_once_its_transcript_holds_one(
    isolated_home: Path,
) -> None:
    project = isolated_home / ".claude" / "projects" / "-work-api"
    project.mkdir(parents=True)
    transcript = project / "s1.jsonl"
    started = [
        {"type": "custom-title", "customTitle": "api"},
        {"type": "user", "isMeta": True, "message": {"content": "<context>"}},
        {"type": "user", "isSidechain": True, "message": {"content": "warm up"}},
    ]
    transcript.write_text("".join(json.dumps(entry) + "\n" for entry in started))

    assert not claude.has_taken_a_prompt(None, "missing")
    assert not claude.has_taken_a_prompt(None, "s1")

    with transcript.open("a") as lines:
        lines.write(json.dumps({"type": "user", "message": {"content": "Go"}}) + "\n")

    assert claude.has_taken_a_prompt(None, "s1")
