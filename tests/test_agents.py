from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from cc_tty import agents, claude, registry, restore, runs, state
from tests.conftest import write_transcript

ID = "00000000-0000-4000-8000-000000000001"


def _write(data):
    path = registry.sessions_dir() / f"{ID}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"session_id": ID, "cwd": "/repo", **data}))
    return path


def test_legacy_record_round_trip():
    path = _write({"extra": 7})
    old = registry.get(ID)
    assert old.agent == "claude"
    old.save()
    assert json.loads(path.read_text())["extra"] == 7
    assert registry.get(ID) == old
    (candidate,) = restore.from_registry(0)
    assert restore.resume_command(candidate).endswith(f"claude --resume {ID}")


def test_same_native_id_independent_update_and_close(monkeypatch):
    _write({})
    key = agents.reference("codex", ID)
    registry.SessionRecord(key, "/repo", config_dir="/codex", agent="codex").save()
    registry.note_lost(key, 123)
    assert registry.get(ID).lost_at is None
    assert registry.get(key).lost_at == 123
    registry.mark_closed(ID, "/repo", None, None)
    assert registry.get(ID).deliberately_ended
    assert not registry.get(key).deliberately_ended
    assert "/codex" not in registry.config_dirs()
    monkeypatch.setattr(
        claude, "find_transcript", lambda *_: pytest.fail("Claude lookup")
    )
    assert not restore.from_registry(0)
    registry.mark_closed(key, "/repo", None, None)
    assert registry.get(key).deliberately_ended


def test_unknown_agent_is_reported_and_never_resumed(isolated_home):
    path = _write({"agent": "future"})
    write_transcript(isolated_home / ".claude", ID, "/repo")
    assert not restore.from_registry(0)
    assert str(path) in state.rejected_log().read_text()
    assert "unknown agent" in state.rejected_log().read_text()
    assert not restore.from_transcripts(0, [None])
    with pytest.raises(ValueError, match="unknown agent"):
        agents.resume("future", ID)


def test_mismatched_agent_rejected():
    _write({"agent": "codex"})
    assert registry.get(ID) is None
    with pytest.raises(ValueError, match="does not belong"):
        registry.SessionRecord("codex_" + ID, "/repo").save()


def test_unknown_run_agent_is_rejected():
    record = runs.create("claude", "/repo", "claude")
    record.other["agent"] = "future"
    record.save()
    assert runs.get(record.run_id) is None
    assert "run agent" in state.rejected_log().read_text()


@pytest.mark.spawns
def test_codex_double_receives_native_id(tmp_path, monkeypatch):
    fake = tmp_path / "codex"
    fake.write_text('#!/bin/sh\necho "$@"\n')
    fake.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert agents.launch("codex", "api", True) == [str(fake), "--no-daemon"]
    args = agents.resume("codex", agents.reference("codex", ID))
    assert subprocess.check_output(args, text=True) == f"--no-daemon resume {ID}\n"


@pytest.mark.parametrize("event", ["close", "start", "turn", "save"])
@pytest.mark.parametrize("agent", [None, "claude", "future"])
def test_writes_preserve_unknown_agent_records(event, agent):
    if agent:
        path = _write({"agent": agent, "extra": 7})
        before = path.read_bytes()
    if event == "close":
        registry.mark_closed(ID, "/repo", None, None)
    elif event == "save":
        registry.SessionRecord(ID, "/repo").save()
    elif event == "turn":
        registry.record_turn({"session_id": ID, "cwd": "/repo"})
    else:
        registry.record_start({"session_id": ID, "cwd": "/repo"})
    if agent == "future":
        assert path.read_bytes() == before
        assert registry.get(ID) is None
        assert not restore.from_registry(0, closed=True)
    else:
        assert registry.get(ID).agent == "claude"
        if agent:
            assert registry.get(ID).other["extra"] == 7


def test_execute_only_codex_binary(tmp_path, monkeypatch):
    binary = tmp_path / "codex"
    binary.touch(mode=0o100)
    monkeypatch.setenv("PATH", str(tmp_path))
    # Root can read execute-only files. Simulate the kernel denial even there.
    original = Path.open

    def execute_only(path, *args, **kwargs):
        if path == binary:
            raise PermissionError
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", execute_only)
    assert agents.launch("codex") == [str(binary), "--no-daemon"]
