"""Read-only access to Claude Code's own files.

Config dirs, accounts, live sessions and transcripts.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from pathlib import Path
from typing import Any

from cc_tty import procs

CLAUDE_SWITCH_WRAPPER = Path(".claude-switch") / "bin" / "claude"


def executable() -> str:
    """The `claude` new tabs run, by its path.

    claude-switch's wrapper when installed: in a terminal, claude-switch picks the
    account from the directory with a prompt hook, which the non-interactive shell
    of a tab never runs, and the `claude` first on PATH is the real one. The wrapper
    picks it the same way, and keeps a CLAUDE_CONFIG_DIR already set. Else the
    `claude` this process would run: a tab's login shell may find another.
    """
    wrapper = Path.home() / CLAUDE_SWITCH_WRAPPER
    if os.access(wrapper, os.X_OK):
        return str(wrapper)
    return shutil.which("claude") or "claude"


# Stops claude-switch's wrapper from picking an account from the cwd.
RUN_DEFAULT_ENV = "CLAUDE_ACC_RUN_DEFAULT"


def account_env(config_dir: str | None) -> str:
    """Shell commands pinning the next `claude` to the account of `config_dir`, the
    default one (~/.claude) when None."""
    if config_dir:
        return f"export CLAUDE_CONFIG_DIR={shlex.quote(config_dir)}"
    return f"unset CLAUDE_CONFIG_DIR; export {RUN_DEFAULT_ENV}=1"


def _object(value: object) -> dict[str, Any]:
    """`value` when it is a JSON object, else an empty one: these files are Claude
    Code's, and one holding a list or a string must not stop a listing."""
    return value if isinstance(value, dict) else {}


def default_config_dir() -> Path:
    return Path.home() / ".claude"


def resolve_config_dir(config_dir: str | None) -> Path:
    return Path(config_dir) if config_dir else default_config_dir()


@cache
def account_email(config_dir: str | None) -> str | None:
    # Without CLAUDE_CONFIG_DIR, Claude keeps its global state in ~/.claude.json,
    # outside the config dir.
    state_file = (
        Path(config_dir) / ".claude.json"
        if config_dir
        else Path.home() / ".claude.json"
    )
    try:
        data = json.loads(state_file.read_text())
    except (OSError, ValueError):
        return None
    email = _object(_object(data).get("oauthAccount")).get("emailAddress")
    return email if isinstance(email, str) else None


@dataclass
class LiveSession:
    session_id: str
    pid: int
    cwd: str
    config_dir: str | None
    kind: str | None
    name: str | None = None
    job_id: str | None = None
    parked_job_id: str | None = None
    started_at: float | None = None
    remote_control: bool = False

    @property
    def interactive(self) -> bool:
        """Whether it is a session in a terminal: no background job (`bg`), nor
        any other kind."""
        return self.kind in (None, "interactive")


def _remote_control(entry: dict[str, Any]) -> bool:
    """Whether the session has Remote Control on: its entry names the bridge, which
    Claude Code sets back to null once Remote Control is turned off."""
    bridge = entry.get("bridgeSessionId")
    return isinstance(bridge, str) and bool(bridge)


def _seconds(milliseconds: object) -> float | None:
    return milliseconds / 1000 if isinstance(milliseconds, (int, float)) else None


def live_sessions(config_dirs: Iterable[str | None]) -> list[LiveSession]:
    """Sessions held by a running Claude process, per Claude's own registry."""
    live = []
    for config_dir in dict.fromkeys(config_dirs):
        for entry in (resolve_config_dir(config_dir) / "sessions").glob("*.json"):
            try:
                data = _object(json.loads(entry.read_text()))
                written_at = entry.stat().st_mtime
            except (OSError, ValueError):
                continue
            pid, session_id = data.get("pid"), data.get("sessionId")
            start = data.get("procStart")
            if not (isinstance(pid, int) and pid and isinstance(session_id, str)):
                continue
            if session_id and procs.is_alive_per_claude(pid, start, written_at):
                live.append(
                    LiveSession(
                        session_id=session_id,
                        pid=pid,
                        cwd=data.get("cwd") or "",
                        config_dir=config_dir,
                        kind=data.get("kind"),
                        name=data.get("name"),
                        job_id=data.get("jobId"),
                        parked_job_id=data.get("parkedJobId"),
                        started_at=_seconds(data.get("startedAt")),
                        remote_control=_remote_control(data),
                    )
                )
    return live


def live_session_ids(config_dirs: Iterable[str | None]) -> set[str]:
    return {s.session_id for s in live_sessions(config_dirs)}


@dataclass
class TranscriptInfo:
    session_id: str
    path: Path
    mtime: float
    cwd: str | None
    title: str | None
    interactive: bool


def read_transcript(path: Path) -> TranscriptInfo:
    cwd = custom_title = ai_title = None
    entrypoint = None
    with path.open(errors="replace") as lines:
        for line in lines:
            try:
                entry = _object(json.loads(line))
            except ValueError:
                continue
            cwd = entry.get("cwd") or cwd
            entrypoint = entry.get("entrypoint") or entrypoint
            if entry.get("type") == "custom-title":
                custom_title = entry.get("customTitle") or custom_title
            elif entry.get("type") == "ai-title":
                ai_title = entry.get("aiTitle") or ai_title
    return TranscriptInfo(
        session_id=path.stem,
        path=path,
        mtime=path.stat().st_mtime,
        cwd=cwd,
        title=custom_title or ai_title,
        interactive=not str(entrypoint or "").startswith("sdk"),
    )


_CHUNK = 1 << 20
_titles: dict[Path, tuple[int, str | None, str | None]] = {}


def transcript_title(path: Path) -> str | None:
    """A transcript's title (its custom title, else its AI title), reading only what
    was written since the last call: transcripts grow to hundreds of megabytes, and
    a title is wanted every few seconds."""
    offset, custom, ai = _titles.get(path, (0, None, None))
    try:
        size = path.stat().st_size
        if size < offset:
            offset, custom, ai = 0, None, None
        with path.open("rb") as transcript:
            transcript.seek(offset)
            carry = b""
            while offset + len(carry) < size:
                chunk = transcript.read(min(_CHUNK, size - offset - len(carry)))
                if not chunk:
                    break
                data = carry + chunk
                end = data.rfind(b"\n") + 1
                for line in data[:end].splitlines():
                    if b'-title"' not in line:
                        continue
                    try:
                        entry = _object(json.loads(line))
                    except ValueError:
                        continue
                    if entry.get("type") == "custom-title":
                        custom = entry.get("customTitle") or custom
                    elif entry.get("type") == "ai-title":
                        ai = entry.get("aiTitle") or ai
                offset += end
                carry = data[end:]
    except OSError:
        return None
    _titles[path] = (offset, custom, ai)
    return custom or ai


@dataclass
class Activity:
    """When a session last worked, the user's last prompt and Claude's last text."""

    last_active: float | None
    last_prompt: str | None
    last_reply: str | None


def _text(content: object) -> str | None:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        texts = [
            b.get("text", "")
            for b in content
            if isinstance(b, dict) and b.get("type") == "text"
        ]
        return "\n".join(texts) if texts else None
    return None


def _timestamp(value: object) -> float | None:
    text = str(value)
    # Before 3.11, fromisoformat rejects the `Z` Claude Code ends timestamps with.
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return None


def read_activity(path: Path) -> Activity:
    """Commands, their output and notifications are not prompts: Claude Code writes
    them as user entries wrapped in tags."""
    last_active = last_prompt = last_reply = None
    with path.open(errors="replace") as lines:
        for line in lines:
            try:
                entry = _object(json.loads(line))
            except ValueError:
                continue
            kind = entry.get("type")
            if kind not in ("user", "assistant") or entry.get("isSidechain"):
                continue
            last_active = _timestamp(entry.get("timestamp")) or last_active
            text = _text(_object(entry.get("message")).get("content"))
            if not text or not text.strip():
                continue
            if kind == "assistant":
                last_reply = text
            elif not entry.get("isMeta") and not text.lstrip().startswith("<"):
                last_prompt = text
    return Activity(last_active, last_prompt, last_reply)


def has_taken_a_prompt(config_dir: str | None, session_id: str) -> bool:
    """Whether the session's transcript holds a prompt of its user or a reply of
    Claude's. A transcript starts before either: with the session's name, its
    mode, what its hooks added."""
    try:
        path = find_transcript(config_dir, session_id)
        if path is None:
            return False
        with path.open(errors="replace") as lines:
            for line in lines:
                try:
                    entry = _object(json.loads(line))
                except ValueError:
                    continue
                if entry.get("isSidechain") or entry.get("isMeta"):
                    continue
                if entry.get("type") in ("user", "assistant"):
                    return True
    except OSError:
        return False
    return False


def find_transcript(config_dir: str | None, session_id: str) -> Path | None:
    matches = list(
        (resolve_config_dir(config_dir) / "projects").glob(f"*/{session_id}.jsonl")
    )
    return max(matches, key=lambda p: p.stat().st_mtime) if matches else None


def recent_transcripts(config_dir: str | None, since: float) -> list[Path]:
    projects = resolve_config_dir(config_dir) / "projects"
    return [p for p in projects.glob("*/*.jsonl") if p.stat().st_mtime >= since]


CLAUDE_SWITCH_ACCOUNTS = Path(".claude-switch") / "accounts"


def extra_config_dirs() -> list[str]:
    """Config dirs besides ~/.claude: CC_TTY_CONFIG_DIRS, the current
    CLAUDE_CONFIG_DIR and claude-switch's accounts."""
    raw = os.environ.get("CC_TTY_CONFIG_DIRS", "")
    dirs = [d for d in raw.split(os.pathsep) if d]
    if current := os.environ.get("CLAUDE_CONFIG_DIR"):
        dirs.append(current)
    accounts = Path.home() / CLAUDE_SWITCH_ACCOUNTS
    if accounts.is_dir():
        dirs += sorted(str(d) for d in accounts.iterdir() if d.is_dir())
    return list(dict.fromkeys(dirs))
