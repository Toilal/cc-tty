"""MCP provider for the Codex terminal footer."""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import re
import sys
import time
import unicodedata
from typing import Any
from uuid import UUID

from cc_tty import (
    __version__,
    agents,
    bindings,
    codex,
    marker,
    procs,
    repos,
    shared_codex,
)
from cc_tty.names import stem
from cc_tty.waiting import files, lock, roster, watcher

Node = dict[str, Any]
URI = "ui://cc-tty/footer"
# How often a footer that finds no watcher starts one.
START_SECONDS = 10.0
TOOL = {
    "name": "statusline",
    "title": "cc-tty",
    "description": "Display the Ghostty session band under the Codex prompt.",
    "inputSchema": {"type": "object", "properties": {}},
    "_meta": {
        "openai/ui": {"entrypoints": [{"type": "statusline", "resourceUri": URI}]}
    },
}


def columns() -> int:
    # MCP uses pipes. The snapshot has no viewport width. Query the local
    # TUI device without reading from it or taking a controlling terminal.
    owner = procs.codex_tui()
    tty = procs.tty_of(owner[0]) if owner else None
    if tty and re.fullmatch(r"/dev/(pts/\d+|tty[a-zA-Z0-9]+)", tty):
        try:
            fd = os.open(tty, os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
            try:
                return os.get_terminal_size(fd).columns or 60
            finally:
                os.close(fd)
        except OSError:
            pass
    return 60


# Consume terminal sequences as a whole before dropping stray control bytes.
_ESCAPES = re.compile(
    r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]?"
    r"|(?:\x1b\]|\x9d).*?(?:\x07|\x1b\\|\x9c|$)"
    r"|(?:\x1b[PX^_]|[\x90\x98\x9e\x9f]).*?(?:\x1b\\|\x9c|$)"
    r"|\x1b[ -/]*(?:[0-~]|$)",
    re.DOTALL,
)


def clean(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError
    # Ignore embedded C0 and DEL before parsing, except BEL and ESC which
    # delimit strings. A new escape may interrupt a partially received CSI.
    label = re.sub(r"[\x00-\x06\x08-\x1a\x1c-\x1f\x7f]", "", value[:256])
    return "".join(c for c in _ESCAPES.sub("", label) if c.isprintable()).strip()


def width(value: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in value)


def fit(value: str, limit: int) -> str:
    if width(value) <= limit:
        return value
    prefix = value[: max(0, limit - 1)]
    while prefix and width(prefix) >= limit:
        prefix = prefix[:-1]
    return prefix + "…" if limit else ""


def left(snapshot: Node, thread: Node) -> list[str]:
    model = thread.get("model", {})
    name = clean(model.get("display_name") or "")
    reasoning = clean(model.get("reasoning_level") or "")
    cwd = clean(thread.get("workspace", {}).get("cwd") or "")
    fields = {
        "model": name,
        "reasoning": reasoning,
        "model-with-reasoning": f"{name} {reasoning}".strip(),
        "current-dir": cwd,
    }
    percent = thread.get("usage", {}).get("context", {}).get("used_percentage")
    if isinstance(percent, (int, float)) and 0 <= percent <= 100:
        fields.update(
            {
                "context-used": f"{percent:g}% used",
                "context-remaining": f"{100 - percent:g}% left",
            }
        )
    items = snapshot.get("config", {}).get("statusline_items", [])
    return [fields[k] for k in marker.visible(items) if fields.get(k)]


def text(value: str, color: str = "primary") -> Node:
    return {
        "type": "text",
        "props": {"color": color},
        "children": [value],
    }


def row(items: list[str], right: list[Node], size: int) -> Node:
    room = size - sum(width(n["children"][0]) for n in right) - 2
    label = fit(" · ".join(items), max(0, room))
    children = [text(label)] if label else []
    if right:
        children += [
            {"type": "spacer"},
            {
                "type": "text",
                "props": {"maxLines": 1, "preserveWhitespace": True},
                "children": right,
            },
        ]
    return {"type": "row", "props": {"gap": 0}, "children": children}


def countdown(key: str, ids: list[str], budget: int) -> str:
    try:
        pending = json.loads((files.state_dir() / "pending.json").read_bytes())
        seconds = math.ceil(pending["deadline"] - time.time())
        if (
            pending["from_session"] == key
            and pending["to_session"] in ids
            and seconds > 0
        ):
            suffix = f" {seconds}s"
            room = min(12, budget - width(suffix) - 3)
            if room > 0:
                return f" → {fit(clean(pending['to_name']), room)}{suffix}"
            if width(suffix) <= budget:
                return suffix
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        pass
    return ""


DOTS = {
    "working": ("⭘", "red"),
    "waiting": ("⭘", "#ff9900"),
    "done": ("◌", "green"),
    "": ("○", "#999999"),
}


def _listed() -> list[Node] | None:
    """The watcher's list, None while no watcher runs or when it cannot be read."""
    if not _watching():
        return None
    try:
        entries = json.loads(roster.roster_path().read_bytes())
        if not isinstance(entries, list):
            return None
        ids: set[str] = set()
        for item in entries:
            key = item["session"]
            if (
                not isinstance(key, str)
                or not key
                or key in ids
                or not clean(item["name"])
                or item["state"] not in DOTS
                or not isinstance(item["since"], (float, int))
                or not isinstance(item["queued"], bool)
            ):
                return None
            ids.add(key)
        return entries
    except (OSError, ValueError, RecursionError, TypeError, KeyError):
        return None


_started_at = float("-inf")


def _watching() -> bool:
    global _started_at
    if lock.is_watching():
        return True
    now = time.monotonic()
    if now - _started_at >= START_SECONDS:
        _started_at = now
        watcher.watch_codex()
    return False


def _entries(key: str, thread: Node, peers: list[Node]) -> list[Node]:
    """The sessions to show, this conversation among them unless several tabs may be
    the one showing it."""
    listed = _listed()
    if listed is None or any(item["session"] == key for item in listed):
        return peers if listed is None else listed
    cwd = thread.get("workspace", {}).get("cwd")
    name = (cwd and repos.name_for(cwd)) or key[-8:]
    # The watcher knows this tab by its process, or by the conversation it left with
    # a `/new`, listed under a name of its own.
    left = {k for k, r in shared_codex.left(codex.home()).items() if r["name"] == name}
    tabs = [
        i
        for i, item in enumerate(listed)
        if item["session"] in left
        or (
            item["session"].startswith(agents.CODEX_TAB_PREFIX)
            and stem(item["name"], name)
        )
    ]
    peer = next((p for p in peers if p["session"] == key), {})
    own = {
        "session": key,
        "name": name,
        "state": peer.get("state", ""),
        "since": peer.get("since", 0),
        "queued": False,
    }
    if not tabs:
        return [own, *listed]
    if len(tabs) == 1:
        listed[tabs[0]] = {**own, "name": listed[tabs[0]]["name"]}
    return listed


def _neighbours(names: list[str], at: int, size: int, timer: str) -> list[Node]:
    count = len(names)
    current = fit(names[at], min(32, size - width(timer)))
    top = [text(current, "accent"), text(timer)]
    space = (size - width(current + timer) - 8) // 2
    single = size - width(current + timer) - 4
    if count == 2 and single >= 4:
        top.append(text("  " + fit(names[1 - at], single) + " ▶"))
    elif space >= 4:
        top.insert(0, text("◀ " + fit(names[at - 1], min(space, 18)) + "  "))
        top.append(text("  " + fit(names[(at + 1) % count], min(space, 18)) + " ▶"))
    return top


def band(
    thread: Node,
    size: int,
    labels: list[str],
    peers: list[Node],
    navigation: list[tuple[str, str]] | None = None,
) -> list[Node]:
    key = agents.reference("codex", str(UUID(thread["id"])))
    entries = _entries(key, thread, peers)
    if len(entries) < 2:
        return []
    ids = [e["session"] for e in entries]
    count = len(ids)
    if len(set(ids)) != count or not all(isinstance(i, str) and i for i in ids):
        return []
    at = ids.index(key) if key in ids else None
    names = [clean(e["name"]) for e in entries]
    states = [e["state"] for e in entries]
    if not all(names) or not all(s in DOTS for s in states):
        return []
    room = size - min(12, size // 2)
    top = [] if at is None else _neighbours(names, at, size, countdown(key, ids, room))
    queued = sorted(
        (e["since"], i)
        for i, e in enumerate(entries)
        if i != at and states[i] == "waiting" and e["queued"] is True
    )
    questions = ""
    if queued:
        questions = "? " + ", ".join(fit(names[i], 14) for _, i in queued[:3])
        if len(queued) > 3:
            questions += f" +{len(queued) - 3}"
    dots = []
    for i, status in enumerate(states):
        dot, color = DOTS[status]
        dots.append(text("●" if i == at else dot, color))
    busy = states.count("working") + states.count("waiting")
    work = ""
    if busy and (
        busy > 1 or any(s == "working" and i != at for i, s in enumerate(states))
    ):
        work = f"{busy} session{'s' if busy != 1 else ''} working  "
    if count > 20 or count + width(work + questions) + 2 > size:
        dots = [text(f"{count}" if at is None else f"{at + 1}/{count}")]
    dot_size = sum(width(n["children"][0]) for n in dots)
    if questions and (size < 60 or dot_size + width(work + questions) + 2 > size):
        questions = f"? {len(queued)}"
    if dot_size + width(work + questions) + 2 > size:
        work = ""
    bottom = [
        text(work, "red"),
        text(questions + "  " if questions else "", "#ff9900"),
        *dots,
    ]
    split = (len(labels) + 1) // 2
    rows = [row(labels[:split], top, size), row(labels[split:], bottom, size)]
    if navigation is not None and at is not None:
        navigation.extend(zip(ids, states))
    return rows


def render(
    snapshot: Node,
    columns: int,
    peers: list[Node] | None = None,
    navigation: list[tuple[str, str]] | None = None,
) -> Node | None:
    thread = snapshot.get("thread", {})
    labels = left(snapshot, thread)
    size = max(1, columns - 6)
    try:
        rows = band(thread, size, labels, peers or [], navigation)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        rows = []
    if not rows:
        return row(labels, [], size) if labels else None
    return {"type": "col", "props": {"gap": 0}, "children": rows}


def respond(method: str, params: Node) -> Node:
    if method == "initialize":
        return {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}, "resources": {}},
            "serverInfo": {"name": "cc-tty", "version": __version__},
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [TOOL]}
    if method == "tools/call" and params.get("name") == "statusline":
        return {"content": [{"type": "text", "text": "Select cc-tty in /statusline."}]}
    if method == "resources/templates/list":
        return {"resourceTemplates": []}
    resource = {"uri": URI, "mimeType": "application/json"}
    if method == "resources/list":
        return {"resources": [dict(resource, name="footer")]}
    if method == "resources/read" and params.get("uri") == URI:
        snapshot = params.get("_meta", {}).get("com.openai/codex-statusline-state", {})
        server = None
        try:
            received = bindings.clock()
            server = procs.codex_server()
            peers = shared_codex.presence(
                codex.home(), snapshot["thread"] if server else None, server
            )
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            RecursionError,
        ):
            peers = []
        navigation: list[tuple[str, str]] = []
        rendered = render(snapshot, columns(), peers, navigation)
        if server and peers:
            with contextlib.suppress(
                OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError
            ):
                bindings.refresh(
                    marker.decode(
                        snapshot.get("config", {}).get("statusline_items", [])
                    ),
                    codex.home(),
                    snapshot["thread"],
                    server,
                    received,
                    peers,
                    navigation,
                )
        return {"contents": [dict(resource, text=json.dumps(rendered))]}
    raise KeyError(method)


def run(args: argparse.Namespace) -> int:
    for line in sys.stdin.buffer:
        reply: Node = {"jsonrpc": "2.0", "id": None}
        try:
            request = json.loads(line)
            if "id" not in request:
                continue
            reply["id"] = request["id"]
            reply["result"] = respond(request["method"], request.get("params", {}))
        except KeyError:
            reply["error"] = {"code": -32601, "message": "Method not found"}
        except (ValueError, TypeError, AttributeError, RecursionError):
            reply["error"] = {"code": -32602, "message": "Invalid request"}
        print(json.dumps(reply), flush=True)
    return 0
