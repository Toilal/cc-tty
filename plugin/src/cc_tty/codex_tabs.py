"""Every Codex tab, found from its process: its conversation once known, never
guessed, and its name in the list both agents share."""

from __future__ import annotations

import json
import time
from collections import Counter
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

from cc_tty import (
    agents,
    codex,
    codex_config,
    codex_daemon,
    codex_title,
    names,
    procs,
    registry,
    repos,
    runs,
)

DAEMON_SECONDS = 1.0
# How often the daemon is asked about a tab whose conversation is not known, or not
# named: often while its client starts, then in case it answers at last.
STARTING_SECONDS = 60.0
ASK_STARTING_SECONDS = 4.0
ASK_SECONDS = 60.0
# The daemon dates a conversation to the second.
CREATED_TOLERANCE_SECONDS = 1.0


@dataclass
class Tab:
    pid: int
    start: str
    started_at: float
    cwd: str
    home: Path
    terminal_id: str | None
    terminal: str | None = None
    client: procs.CodexClient | None = None
    launch: str | None = None
    thread: str | None = None
    name: str = ""
    # Its conversation still has the name cc-tty gave it in another tab.
    misnamed: bool = False
    # The conversation several tabs claim, tied to none.
    contested: str | None = None
    # The name Codex lists its conversation under.
    listed: str | None = None
    title: codex_title.Title | None = None
    entry: dict[str, Any] = field(default_factory=dict)

    @property
    def own_id(self) -> str:
        """What the tab goes by until its conversation is known."""
        return agents.codex_tab(self.pid, self.start)

    @property
    def session_id(self) -> str:
        return agents.reference("codex", self.thread) if self.thread else self.own_id

    @property
    def shared(self) -> bool:
        """Whether the daemon of this machine runs its conversation."""
        if self.client is None:
            return self.launch is not None
        command = self.client.command
        if command.local or command.remote is None:
            return not command.local and not command.configured
        return command.remote == "unix://"

    @property
    def resumed(self) -> str | None:
        """The conversation its command line names."""
        if self.client is None or self.client.command.conversation != "resume":
            return None
        with suppress(ValueError, TypeError, AttributeError):
            return str(UUID(self.client.command.target))
        return None

    def due(self) -> bool:
        now = time.time()
        starting = now - self.started_at < STARTING_SECONDS
        every = ASK_STARTING_SECONDS if starting else ASK_SECONDS
        return bool(now - self.entry.get("asked", 0) >= every)


@dataclass(frozen=True)
class Shown:
    """A conversation an open tab shows, as last listed."""

    session_id: str
    pid: int
    start: str
    opened_at: float
    # Its daemon's hooks tell what it does, not the tab's own.
    shared: bool


def shown() -> list[Shown]:
    records = codex.live()
    owned = Counter(r.session_id for r in records)
    found = [
        Shown(r.session_id, r.claude_pid, r.proc_start, r.started_at, False)
        for r in records
        if owned[r.session_id] == 1 and r.claude_pid and r.proc_start
    ]
    pids = {r.claude_pid for r in records}
    others = [
        Shown(
            agents.reference("codex", e["thread"]),
            e["pid"],
            e["start"],
            e["at"],
            bool(e.get("shared")),
        )
        for e in names.given()
        if e.get("agent") == "codex" and e.get("thread") and e["pid"] not in pids
    ]
    claims = Counter(s.session_id for s in others)
    return found + [
        s for s in others if s.session_id not in owned and claims[s.session_id] == 1
    ]


def tabs(live: list[str | None]) -> list[Tab]:
    """The Codex tabs open on this machine, `live` being the names of the running
    Claude sessions."""
    known = {(e["pid"], e["start"]): e for e in names.given()}
    found = _found(known)
    before = {(tab.pid, tab.start): dict(tab.entry) for tab in found}
    _identify(found)
    _name(found, live)
    _show(found)
    for tab in found:
        tab.title = _title(tab)
    _record(found)
    noted = _note_ended()
    entries = [
        {
            **tab.entry,
            "agent": "codex",
            "pid": tab.pid,
            "start": tab.start,
            "name": tab.name,
            "at": tab.started_at,
            "thread": tab.thread,
            "shared": tab.shared,
        }
        for tab in found
    ]
    changed = [e for e in entries if e != before[e["pid"], e["start"]]]
    if changed or noted:
        with suppress(OSError):
            names.record(changed, forget=noted)
    return found


def still_runs(pid: int, session_id: str) -> bool:
    """Whether the tab listed as `session_id` still runs in this process."""
    known = {(e["pid"], e["start"]): e for e in names.given()}
    return any(
        tab.pid == pid and session_id in (tab.session_id, tab.own_id)
        for tab in _found(known)
    )


def recorded_as(pid: int, session_id: str) -> str:
    """The session record of the tab listed as `session_id`: that of the conversation
    it showed last, once it is tied to none, unless another tab claims it too."""
    given = [e for e in names.given() if "recorded" in e]
    key = next((e["recorded"] for e in given if e["pid"] == pid), None)
    if key is None or any(e["recorded"] is None for e in given):
        return session_id
    return str(key)


def _found(known: dict[tuple[int, str], dict[str, Any]]) -> list[Tab]:
    clients = {client.pid: client for client in procs.codex_clients()}
    found = []
    records = codex.selectable()
    for record in records:
        if record.claude_pid is None or record.proc_start is None:
            continue
        client = clients.pop(record.claude_pid, None)
        found.append(
            Tab(
                pid=record.claude_pid,
                start=record.proc_start,
                started_at=client.started_at if client else record.started_at,
                cwd=record.cwd,
                home=Path(record.config_dir or codex.home()),
                terminal_id=record.terminal_id,
                terminal=record.terminal,
                client=client,
                launch=record.other.get("launch"),
                thread=agents.native_id("codex", record.session_id),
            )
        )
    owned = {agents.native_id("codex", r.session_id) for r in codex.live()}
    others = [
        Tab(
            pid=client.pid,
            start=client.start,
            started_at=client.started_at,
            cwd=client.cwd,
            home=Path(client.home or Path.home() / ".codex").expanduser().resolve(),
            terminal_id=client.surface,
            terminal=client.terminal,
            client=client,
        )
        for client in clients.values()
    ]
    for tab in others:
        entry = known.get((tab.pid, tab.start), {})
        # A client carrying cc-tty's marker tells its conversation itself.
        if tab.client and not tab.client.marked:
            tab.thread = entry.get("thread") or tab.resumed
    claims = Counter(tab.thread for tab in others)
    for tab in others:
        if tab.thread in owned or claims[tab.thread] > 1:
            tab.contested, tab.thread = tab.thread, None
    found += others
    for tab in found:
        tab.entry = dict(known.get((tab.pid, tab.start), {}))
        # Worked out from the clock on Linux, it varies from one reading to the next.
        tab.started_at = tab.entry.get("at", tab.started_at)
        if tab.entry.get("thread") != tab.thread:
            for told in ("titled", "resumed", "asked", "ours", "read", "title"):
                tab.entry.pop(told, None)
    return sorted(found, key=lambda tab: (tab.started_at, tab.pid))


def _directory(path: str) -> str:
    return str(Path(path).resolve())


def _identify(found: list[Tab]) -> None:
    """Tie a client to its conversation when the daemon leaves no doubt: the client
    was never unidentified along with another of its directory, and the conversation
    is the only one started there since."""
    unknown = [tab for tab in found if tab.thread is None and tab.shared]
    crowd = Counter((tab.home, _directory(tab.cwd)) for tab in unknown)
    for tab in unknown:
        # The conversation of one that closes stays loaded: the last tab left could
        # be tied to it.
        if crowd[tab.home, _directory(tab.cwd)] > 1:
            tab.entry["doubtful"] = True
    asking = [
        tab
        for tab in unknown
        if not tab.entry.get("doubtful")
        and tab.client
        and not tab.client.marked
        and tab.client.command.conversation is None
        and tab.due()
    ]
    if not asking:
        return
    claimed = {tab.thread for tab in found} | {tab.resumed for tab in found}
    claimed |= {
        run.session_id.removeprefix(agents.CODEX_PREFIX)
        for run in runs.all_records()
        if run.kind == "codex" and run.session_id
    }
    for home in {tab.home for tab in asking}:
        here = [tab for tab in asking if tab.home == home]
        for tab in here:
            tab.entry["asked"] = time.time()
        with suppress(OSError):
            threads = [t for t in _threads(home) if t["id"] not in claimed]
            for tab in here:
                mine = [
                    t
                    for t in threads
                    if t["createdAt"] >= int(tab.started_at) - CREATED_TOLERANCE_SECONDS
                    and _directory(t["cwd"]) == _directory(tab.cwd)
                ]
                if len(mine) == 1:
                    tab.thread = mine[0]["id"]
                    tab.entry["titled"] = bool(mine[0].get("name"))


def _threads(home: Path) -> list[dict[str, Any]]:
    """The conversations the daemon runs for a person."""
    threads = []
    with codex_daemon.Daemon(home, DAEMON_SECONDS) as daemon:
        for thread_id in daemon.request("thread/loaded/list").get("data") or []:
            try:
                answer = daemon.request("thread/read", threadId=thread_id)
            except codex_daemon.Refused:
                continue
            thread = answer.get("thread")
            if (
                isinstance(thread, dict)
                and isinstance(thread.get("source"), str)
                and thread["source"] != "exec"
                and thread.get("threadSource") in (None, "user")
                and not thread.get("ephemeral")
                and isinstance(thread.get("createdAt"), (int, float))
                and isinstance(thread.get("cwd"), str)
            ):
                with suppress(ValueError, TypeError, AttributeError):
                    threads.append({**thread, "id": str(UUID(thread["id"]))})
    return threads


def _titles(home: Path) -> dict[str, list[str]]:
    """Each conversation's successive names, from Codex's own index."""
    found: dict[str, list[str]] = {}
    try:
        lines = (home / "session_index.jsonl").read_text(errors="replace").splitlines()
    except OSError:
        return found
    for line in lines:
        with suppress(ValueError, TypeError, KeyError, RecursionError):
            entry = json.loads(line)
            history = found.setdefault(entry["id"], [])
            if entry["thread_name"] not in history[-1:]:
                history.append(entry["thread_name"])
    return found


def _name(found: list[Tab], live: list[str | None]) -> None:
    titles = {home: _titles(home) for home in {tab.home for tab in found}}
    unnamed = []
    for tab in found:
        history = titles[tab.home].get(tab.thread or "", [])
        last = tab.listed = history[-1] if history else None
        if "resumed" not in tab.entry and tab.thread:
            tab.entry["resumed"] = bool(history) and tab.thread == tab.resumed
            if last and names.stem(last, _base(tab)):
                tab.entry["ours"] = last
        since = history[tab.entry.get("read", len(history)) :]
        if any(name != tab.entry.get("ours") for name in since):
            tab.entry.pop("ours", None)
        tab.entry["read"] = len(history)
        ours = last is not None and last == tab.entry.get("ours")
        tab.entry["titled"] = bool(history or tab.entry.get("titled"))
        run = _launcher(tab)
        # Codex titles by itself, once, a conversation that has no name: only a
        # name it was resumed under, or a second one, is somebody's choice.
        chosen = not ours and (
            len(set(history)) > 1 or (tab.entry.get("resumed") and not run)
        )
        if last and not chosen and not ours:
            tab.entry["title"] = last
        else:
            tab.entry.pop("title", None)
        name = last if chosen else run.name if run else tab.entry.get("name")
        tab.name = runs.clean_name(name or "")
        if not tab.name:
            unnamed.append(tab)
        tab.misnamed = ours
    if unnamed:
        _name_new(found, unnamed, live)
    for tab in found:
        tab.misnamed = tab.misnamed and tab.entry["ours"] != tab.name


def _name_new(found: list[Tab], unnamed: list[Tab], live: list[str | None]) -> None:
    try:
        with names.allocation_lock():
            _allocate(found, unnamed, live)
            names.record(
                [
                    {
                        **tab.entry,
                        "agent": "codex",
                        "pid": tab.pid,
                        "start": tab.start,
                        "name": tab.name,
                        "at": tab.started_at,
                    }
                    for tab in unnamed
                ]
            )
    except OSError:
        _allocate(found, unnamed, live)


def _base(tab: Tab) -> str:
    return runs.clean_name(repos.name_for(tab.cwd)) or "session"


def _launcher(tab: Tab) -> runs.RunRecord | None:
    """The running Codex tab cc-tty opened, whose name is the tab's."""
    run_id = procs.environ_var(tab.pid, runs.RUN_ID_ENV)
    run = runs.get(run_id) if run_id else None
    return run if run and run.kind == "codex" and run.running else None


def _allocate(found: list[Tab], unnamed: list[Tab], live: list[str | None]) -> None:
    given = {(e["pid"], e["start"]): e["name"] for e in names.given()}
    taken = names.taken([*live, *(tab.name for tab in found if tab not in unnamed)])
    for tab in unnamed:
        ours = tab.entry.get("ours")
        others = taken | {t.entry.get("title") for t in found if t is not tab}
        base = ours and (ours if ours not in others else names.stem(ours, _base(tab)))
        # Another command may have named it since it was read.
        tab.name = given.get((tab.pid, tab.start)) or names.unique(
            base or _base(tab), others
        )
        taken.add(tab.name)


def _command(tab: Tab) -> procs.CodexCommand:
    return tab.client.command if tab.client else procs.CodexCommand()


def _shows_name(tab: Tab) -> bool:
    command = _command(tab)
    return codex_config.title_shows_name(tab.home, command.profile, command.title)


def _title(tab: Tab) -> codex_title.Title:
    command = _command(tab)
    items = codex_config.title_items(tab.home, command.profile, command.title)
    return codex_title.expected(items, tab.listed, repos.tree_name(tab.cwd))


def _record(found: list[Tab]) -> None:
    """Keep a session record of each tab, for `restore` to find after a crash. A tab
    no longer tied to its conversation, or one of several that claim it, stands for
    that conversation unless another tab does already: it is restored once."""
    kept = {tab.session_id for tab in found if tab.thread}
    for tab in found:
        before = tab.entry.get("recorded")
        key: str | None = tab.session_id
        if tab.thread is None:
            last = agents.reference("codex", tab.contested) if tab.contested else before
            if last and not last.startswith(agents.CODEX_TAB_PREFIX):
                key = None if last in kept else last
                kept.add(last)
        # A state directory that cannot be written costs the record, not the tab.
        with suppress(OSError):
            if before and before != key:
                registry.note_left(before, tab.pid, tab.start)
            if key:
                _note_open(tab, key)
            tab.entry["recorded"] = key


def _note_ended() -> list[dict[str, Any]]:
    """The tabs gone since the last look, their end dated. One whose end cannot be
    written is left to the next look."""
    noted = []
    closed = False
    for entry in names.ended():
        with suppress(OSError):
            closed |= registry.note_gone(
                entry["recorded"], entry["pid"], entry["start"]
            )
            noted.append(entry)
    if closed:
        with suppress(OSError):
            runs.settle_later()
    return noted


def _note_open(tab: Tab, key: str) -> None:
    terminal = procs.terminal_of(tab.pid)

    def rollout() -> str | None:
        if key.startswith(agents.CODEX_TAB_PREFIX):
            return None
        path = codex.rollout(tab.home, agents.native_id("codex", key))
        return str(path) if path else None

    registry.note_open(
        registry.SessionRecord(
            session_id=key,
            agent="codex",
            cwd=tab.cwd,
            config_dir=str(tab.home),
            claude_pid=tab.pid,
            proc_start=tab.start,
            terminal_id=tab.terminal_id,
            terminal=tab.terminal,
            terminal_pid=terminal[0] if terminal else None,
            terminal_start=terminal[1] if terminal else None,
            started_at=tab.started_at,
            name=tab.name,
            shared=tab.shared,
        ),
        rollout,
    )


def _show(found: list[Tab]) -> None:
    """Give a conversation without a name its tab's, where the title shows it.
    Elsewhere it would only cost the title Codex gives a conversation by itself."""
    asking = [
        tab
        for tab in found
        if tab.shared
        and tab.thread
        and (tab.misnamed or not tab.entry["titled"])
        and tab.entry.get("shown") != tab.thread
        and (tab.due() or tab.entry.get("thread") != tab.thread)
        and _shows_name(tab)
    ]
    for home in {tab.home for tab in asking}:
        here = [tab for tab in asking if tab.home == home]
        for tab in here:
            tab.entry["asked"] = time.time()
        with suppress(OSError), codex_daemon.Daemon(home, DAEMON_SECONDS) as daemon:
            for tab in here:
                with suppress(codex_daemon.Refused):
                    daemon.request(
                        "thread/name/set", threadId=tab.thread, name=tab.name
                    )
                    tab.entry["shown"] = tab.thread
                    tab.entry["ours"] = tab.listed = tab.name
