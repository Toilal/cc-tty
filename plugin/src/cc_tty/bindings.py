"""One private record per launch, renewed by the displayed thread's provider."""

from __future__ import annotations

import time
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID

from cc_tty import agents, attention, locks, procs, registry, state

if TYPE_CHECKING:
    from cc_tty.sessions import Session

TTL = 4.0
CONFIRM = 2.5


def directory() -> Path:
    return state.state_dir() / "codex" / "clients"


def path(token: str) -> Path:
    return directory() / f"{UUID(token).hex}.json"


def cleanup() -> None:
    for source in directory().glob("*.json"):
        with suppress(OSError):
            if source.stat().st_mtime < time.time() - 86400:
                data = state.read_json(source)
                if (
                    not isinstance(data, dict)
                    or not isinstance(data.get("root"), int)
                    or not procs.is_alive(data["root"], data.get("start"))
                ):
                    source.unlink()
                    source.with_suffix(".lock").unlink(missing_ok=True)


def _client(data: dict[str, Any], token: str) -> tuple[int, str] | None:
    root = data["root"]
    if (
        not isinstance(root, int)
        or root <= 1
        or not data["start"]
        or not procs.is_alive(root, data["start"])
    ):
        return None
    if "relay" in data:
        relay = data["relay"]
        child = procs.info(root)
        if (
            not child
            or child.parent != relay
            or not procs.is_alive(relay, data["relay_start"])
            or not procs.foreground(relay)
            or not data["outer_tty"]
            or procs.tty_of(relay) != data["outer_tty"]
            or procs.environ_var(relay, "GHOSTTY_SURFACE_ID") != data["surface"]
            or procs.environ_var(relay, "TERM_PROGRAM") != data["terminal"]
        ):
            return None
    client = procs.shared_client(root, token)
    if not client:
        return None
    pid, start = client
    if (
        not data["tty"]
        or procs.tty_of(pid) != data["tty"]
        or (procs.LINUX and not data["surface"])
        or not procs.in_supported_terminal(data["surface"], data["terminal"])
        or procs.environ_var(pid, "GHOSTTY_SURFACE_ID") != data["surface"]
        or procs.environ_var(pid, "TERM_PROGRAM") != data["terminal"]
        or not procs.is_alive(pid, start)
    ):
        return None
    return client


def clock() -> float:
    return time.clock_gettime(time.CLOCK_MONOTONIC)


def refresh(
    token: str | None,
    home: Path,
    thread: dict[str, Any],
    server: str,
    received: float,
    peers: list[dict[str, Any]],
    band: list[tuple[str, str]] | None = None,
) -> None:
    if not token or UUID(token).hex != token:
        return
    key = agents.reference("codex", str(UUID(thread["id"])))
    peer = next((x for x in peers if x["session"] == key), None)
    if not peer:
        return
    source = path(token)
    data = state.read_json(source)
    if not isinstance(data, dict) or not (client := _client(data, token)):
        return
    pid, start = client
    # Ignore an old provider that was interrupted mid-read during /resume.
    with locks.exclusive(source.with_suffix(".lock"), 0.25, 0.01):
        prior = state.read_json(source)
        if not prior or prior.get("read", 0) >= received or clock() - received >= TTL:
            return
        if prior.get("pid", pid) != pid or prior.get("client_start", start) != start:
            return
        resumed = received - prior.get("read", 0) >= TTL or "read" not in prior
        prior.update(
            session=key,
            pid=pid,
            client_start=start,
            server=server,
            read=received,
            home=str(home),
            cwd=thread["workspace"]["cwd"],
        )
        if "relay" in prior:
            prior["band"] = band
        changed = attention.display(
            key,
            pid,
            start,
            peer["state"],
            peer["since"],
            peer.get("order"),
            prior["at"],
        )
        # A focus confirmation reading this timestamp must also see its activity.
        state.write_json(source, prior)
    if changed or resumed:
        from cc_tty.waiting import watcher

        watcher.ensure_watching()


def live() -> list[registry.SessionRecord]:
    found = []
    for source in directory().glob("*.json"):
        try:
            data = state.read_json(source)
            if (
                not isinstance(data, dict)
                or not 0 <= clock() - data.get("read", 0) < TTL
            ):
                continue
            server, _, start = data["server"].partition(":")
            if not start or not procs.is_alive(int(server), start):
                continue
            key = data["session"]
            UUID(agents.native_id("codex", key))
            if UUID(source.stem).hex != source.stem:
                continue
            if not isinstance(data["cwd"], str) or not data["cwd"]:
                continue
            client = _client(data, source.stem)
            if not client or client != (data["pid"], data["client_start"]):
                continue
            found.append(
                registry.SessionRecord(
                    session_id=key,
                    agent="codex",
                    cwd=data["cwd"],
                    config_dir=data["home"],
                    claude_pid=client[0],
                    proc_start=client[1],
                    terminal_id=data["surface"],
                    terminal=data["terminal"],
                    started_at=float(data["at"]),
                    other={"launch": source.stem, "read": data["read"]},
                )
            )
        except (
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            OverflowError,
            OSError,
        ):
            continue
    return found


def displayed_until(session: Session) -> float | None:
    """Return the exclusive deadline of a verified, uncontested display."""
    if not session.launch:
        return None
    source = path(session.launch)
    data = state.read_json(source)
    if not (
        isinstance(data, dict)
        and data.get("session") == session.session_id
        and data.get("pid") == session.pid
        and data.get("client_start")
        and isinstance(data.get("read"), (float, int))
        and 0 <= clock() - data["read"] < TTL
    ):
        return None
    for sibling in directory().glob("*.json"):
        if sibling == source:
            continue
        other = state.read_json(sibling)
        if (
            isinstance(other, dict)
            and other.get("session") == session.session_id
            and isinstance(other.get("read"), (float, int))
            and 0 <= clock() - other["read"] < TTL
        ):
            return None
    return float(data["read"]) + TTL


def confirm(session: Session) -> bool:
    """Require a new read after selection. Never focus from a cached roster."""
    from cc_tty import codex

    if not session.launch:
        return True
    requested = clock()
    source = path(session.launch)
    while clock() - requested < CONFIRM:
        data = state.read_json(source)
        if not isinstance(data, dict) or data.get("session") != session.session_id:
            return False
        if isinstance(data.get("read"), (float, int)) and data["read"] > requested:
            return any(
                r.claude_pid == session.pid
                and r.session_id == session.session_id
                and r.terminal_id == session.terminal_id
                and r.other.get("launch") == session.launch
                and r.other["read"] > requested
                for r in codex.selectable()
            )
        time.sleep(0.05)
    return False


def terminal_device(session: Session) -> str | None:
    if session.launch:
        data = state.read_json(path(session.launch))
        if isinstance(data, dict) and "relay" in data:
            if (
                data.get("session") != session.session_id
                or data.get("pid") != session.pid
            ):
                return None
            return str(data["outer_tty"]) if data.get("outer_tty") else None
    return procs.tty_of(session.pid)
