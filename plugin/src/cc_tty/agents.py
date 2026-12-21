"""Agent-native commands and the keys shared by registry, layout and watcher."""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Literal

from cc_tty import claude, naming, state

Agent = Literal["claude", "codex"]
# Claude's existing keys stay addressable in snapshots and open terminals.
CODEX_PREFIX = "codex_"
# A Codex tab whose conversation is not known, by its process.
CODEX_TAB_PREFIX = CODEX_PREFIX + "tab-"


def reference(agent: Agent, native: str) -> str:
    key = CODEX_PREFIX + native if agent == "codex" else native
    native_id(agent, key)
    return key


def codex_tab(pid: int, start: str) -> str:
    """What a Codex tab goes by until its conversation is known."""
    return f"{CODEX_TAB_PREFIX}{pid}-{re.sub(r'[^0-9A-Za-z]', '', start)}"


def native_id(agent: Agent, session_id: str) -> str:
    if agent not in ("claude", "codex"):
        raise ValueError(f"unknown agent: {agent!r}")
    if not state.is_id(session_id):
        raise state.InvalidId(f"not an id: {session_id!r}")
    if (agent == "codex") != session_id.startswith(CODEX_PREFIX):
        raise ValueError(f"session {session_id!r} does not belong to {agent}")
    native = session_id.removeprefix(CODEX_PREFIX)
    if not native:
        raise ValueError("empty Codex session id")
    return native


def executable(agent: Agent) -> str:
    if agent == "claude":
        return claude.executable()
    if agent == "codex":
        path = shutil.which("codex")
        if not path:
            raise FileNotFoundError("Install Codex CLI and put codex on PATH")
        return str(Path(path).absolute())
    raise ValueError(f"unknown agent: {agent!r}")


def launch(
    agent: Agent,
    name: str | None = None,
    remote_control: bool = False,
    shared: bool = False,
) -> list[str]:
    """With `shared`, Codex runs on its shared daemon, not on a server of its own."""
    args = [executable(agent)]
    if agent == "claude":
        if name:
            args += ["--name", name]
        if remote_control:
            # The optional value may start with a dash.
            args.append(f"--remote-control={name}" if name else "--remote-control")
    else:
        # Ghostty can launch the tab with a different PATH. Resolve the npm
        # entry point's interpreter here as well as the script itself.
        try:
            with Path(args[0]).open("rb") as stream:
                npm = stream.readline(64).split() == [b"#!/usr/bin/env", b"node"]
        except PermissionError:
            # Native executables can be execute-only.
            npm = False
        if npm:
            node = shutil.which("node")
            if not node:
                raise FileNotFoundError(
                    "Install Node.js and put node on PATH for Codex"
                )
            args.insert(0, str(Path(node).absolute()))
        # Shared app-server hooks cannot identify the tab that owns a session.
        if not shared:
            args.append("--no-daemon")
    return args


def resume(agent: Agent, session_id: str, shared: bool = False) -> list[str]:
    """`shared`: as a client of Codex's shared daemon, which has to run."""
    native = native_id(agent, session_id)
    if agent == "codex":
        return [
            *launch(agent, shared=shared),
            *(naming.ATTACHED if shared else ()),
            "resume",
            native,
        ]
    return [executable(agent), "--resume", native]
