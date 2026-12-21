from __future__ import annotations

import importlib.util
import io
import json
from uuid import uuid4

import pytest

from cc_tty import codex, codex_setup, selfcmd
from cc_tty.cli import main

ENABLED = '[plugins."cc-tty@cc-tty"]\nenabled = true\n'
pytestmark = pytest.mark.skipif(
    not (importlib.util.find_spec("tomllib") or importlib.util.find_spec("tomli")),
    reason="No TOML parser available",
)


@pytest.fixture
def config(monkeypatch, isolated_home):
    monkeypatch.setenv("CODEX_HOME", str(isolated_home / "custom"))
    home = codex.home()
    home.mkdir()
    monkeypatch.setattr(selfcmd, "SRC", home / "plugins/cache/cc-tty/cc-tty/1/src")
    return home / "config.toml"


def start(monkeypatch):
    payload = {
        "hook_event_name": "SessionStart",
        "session_id": str(uuid4()),
        "cwd": "/src",
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert main(["hook", "codex"]) == 0


@pytest.mark.parametrize(
    "section",
    ["", "[tui]", "[tui] # mine\r\nstatus_line = ['model']\r\n[other]\r\nx = 1\r\n"],
)
def test_first_start_only(config, monkeypatch, section):
    original = ENABLED + section
    config.write_bytes(original.encode())
    config.chmod(0o640)
    start(monkeypatch)
    assert config.stat().st_mode & 0o777 == 0o640
    updated = config.read_bytes().decode()
    newline = "\r\n" if "\r\n" in original else "\n"
    assert updated.count(codex_setup.PROVIDER) == 1
    assert (
        updated.replace(codex_setup.PROVIDER + newline, "").strip()
        == (original if section else ENABLED + "\n[tui]").strip()
    )
    config.write_text(ENABLED)
    start(monkeypatch)
    assert config.read_text() == ENABLED


@pytest.mark.parametrize(
    "text",
    [
        ENABLED + '[tui]\nstatus_line_provider = "default"',
        ENABLED + '[tui.status_line_provider]\nserver="other"\ntool="tool"',
        ENABLED + "[tui",
        ENABLED + 'notes="""\n[tui]\n"""\n',
        ENABLED.replace("true", "false"),
        "[tui]\n",
    ],
)
def test_preserve_config(config, monkeypatch, text):
    config.write_text(text)
    start(monkeypatch)
    assert config.read_text() == text


def test_manual_hook_and_symlink(config, monkeypatch):
    target = config.with_suffix(".original")
    target.write_text(ENABLED)
    config.symlink_to(target)
    start(monkeypatch)
    assert config.is_symlink()
    assert target.read_text() == ENABLED
    config.unlink()
    config.write_text(ENABLED)
    monkeypatch.setattr(selfcmd, "SRC", config.parent / "manual/src")
    start(monkeypatch)
    assert config.read_text() == ENABLED
