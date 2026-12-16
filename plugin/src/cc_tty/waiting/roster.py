"""The sessions in Ghostty as the band lists them (`sessions.json`, in the `order`
option's order), where each sits among Ghostty's tabs (`tabs.json`), the queue of
those waiting for the user, and the session whose terminal has the keyboard.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from cc_tty import attention, layout, sessions, state
from cc_tty.waiting import files

TABS = "tabs"
ORDERS = (TABS, "waiting", "oldest", "newest")
_RANKS = {attention.WAITING: 0, attention.DONE: 1, "": 2, attention.WORKING: 3}


@dataclass
class Entry:
    session: sessions.Session
    state: str
    since: float

    @property
    def name(self) -> str:
        name = self.session.name or self.session.session_id[:8]
        return f"[Codex] {name}" if self.session.agent == "codex" else name

    @property
    def started(self) -> float:
        return self.session.started_at


def order() -> str:
    """How the band lists the sessions (the `order` option, the mod's last word)."""
    try:
        found = (files.state_dir() / "order").read_text().strip()
    except OSError:
        return TABS
    return found if found in ORDERS else TABS


def set_order(value: str) -> None:
    if value not in ORDERS or value == order():
        return
    state.write_text(files.state_dir() / "order", value)


def roster(
    live: list[sessions.Session],
    states: dict[str, attention.Attention],
    by: str = "waiting",
    places: dict[str, int] | None = None,
) -> list[Entry]:
    """Every session in Ghostty, as the band lists them. `waiting`: the questions
    first, then the finished turns, each the longest waiting first, then the
    sessions in no known state, then those at work. `tabs`: at their place among
    Ghostty's tabs (`places`, see `Tabs`), the panes of a tab by start, the sessions
    of no known place last. `oldest`, `newest`: by start."""
    found = []
    for session in live:
        if not session.in_supported_terminal:
            continue
        state = states.get(session.session_id)
        found.append(
            Entry(session, state.state if state else "", state.at if state else 0.0)
        )
    if by == TABS:
        at = places or {}
        last = len(at) + len(found)
        return sorted(
            found,
            key=lambda e: (at.get(e.session.session_id, last), e.started, e.name),
        )
    if by in ("oldest", "newest"):
        return sorted(found, key=lambda e: (e.started, e.name), reverse=by == "newest")
    return sorted(found, key=lambda e: (_RANKS.get(e.state, 2), e.since, e.name))


@dataclass
class Tabs:
    """Where each session sits among Ghostty's tabs, window by window. A tab's title
    is its focused pane's, so a session in a pane the user is not on shows in no
    title: its tab is learned when the user moves between the panes of a tab, one
    session leaving the titles as another one comes in, and kept (`tabs.json`)."""

    mates: dict[str, str]
    shown: list[str]

    @classmethod
    def load(cls) -> Tabs:
        path = files.state_dir() / "tabs.json"
        data = state.read_json(path)
        if data is None:
            return cls({}, [])
        try:
            return cls(dict(data["mates"]), list(data["shown"]))
        except (ValueError, KeyError, TypeError) as error:
            state.rejected(path, repr(error))
            return cls({}, [])

    def save(self) -> None:
        state.write_json(files.state_dir() / "tabs.json", asdict(self))

    def _join(self, a: str, b: str) -> None:
        group, other = self.mates.get(a, a), self.mates.get(b, b)
        for session, g in list(self.mates.items()):
            if g == other:
                self.mates[session] = group
        self.mates[a] = self.mates[b] = group

    def update(
        self, titles: list[list[str]], live: list[sessions.Session]
    ) -> dict[str, int]:
        """Each session's place, from the windows' tab titles in order."""
        shown = [sid for window in layout.match(titles, live) for sid in window]
        alive = {s.session_id for s in live}
        gone = [s for s in self.shown if s not in shown and s in alive]
        came = [s for s in shown if s not in self.shown]
        before = (self.mates.copy(), self.shown)
        if self.shown and len(gone) == 1 and len(came) == 1:
            self._join(gone[0], came[0])
        self.mates = {s: g for s, g in self.mates.items() if s in alive}
        self.shown = shown
        if (self.mates, self.shown) != before:
            self.save()
        position = {sid: i for i, sid in enumerate(shown)}
        places = dict(position)
        for session, group in self.mates.items():
            if session in places:
                continue
            seen = [
                position[m]
                for m, g in self.mates.items()
                if g == group and m in position
            ]
            if seen:
                places[session] = seen[0]
        return places


def roster_path() -> Path:
    return files.state_dir() / "sessions.json"


def write_roster(entries: list[Entry] | None, queued: set[str] | None = None) -> None:
    """The band's list as the watcher last saw it: each session's id, name and
    state, and whether it is in the queue (a switch may take the user to it)."""
    path = roster_path()
    if entries is None:
        path.unlink(missing_ok=True)
        return
    state.write_json(
        path,
        [
            {
                "session": e.session.session_id,
                "name": e.name,
                "state": e.state,
                "since": e.since,
                "queued": e.session.session_id in (queued or set()),
            }
            for e in entries
        ],
    )


def note_state(session_id: str, new_state: str) -> None:
    """A session's new state in the band's list at once, ahead of the watcher's
    next look (which may reorder the list)."""

    def note(listed: Any) -> Any:
        if not isinstance(listed, list):
            return None
        changed = False
        for entry in listed:
            if isinstance(entry, dict) and entry.get("session") == session_id:
                changed = entry.get("state") != new_state
                entry["state"] = new_state
        return listed if changed else None

    if roster_path().exists():
        state.update(roster_path(), note)


def listed_ids() -> list[str]:
    """The band's list as last written, its ids in order."""
    path = roster_path()
    listed = state.read_json(path)
    if listed is None:
        return []
    try:
        return [str(e["session"]) for e in listed]
    except (KeyError, TypeError) as error:
        state.rejected(path, repr(error))
        return []


def queue(
    live: list[sessions.Session],
    states: dict[str, attention.Attention],
    leaving_out: str | None = None,
) -> list[Entry]:
    """The sessions in Ghostty waiting for the user, not yet visited: questions
    first, then finished turns, each the longest waiting first."""
    found = []
    for session in live:
        state = states.get(session.session_id)
        if (
            session.session_id == leaving_out
            or not session.in_supported_terminal
            or state is None
            or state.other.get("codex_pid", session.pid) != session.pid
            or state.served
            or state.state not in (attention.WAITING, attention.DONE)
        ):
            continue
        found.append(Entry(session, state.state, state.at))
    return sorted(found, key=lambda e: (e.state != attention.WAITING, e.since))


def focused_session(title: str | None, live: list[sessions.Session]) -> str | None:
    """The Claude session whose terminal has the keyboard, by the name its title
    shows; None for a title no single session's name matches (a shell, a dev server,
    a session without a name)."""
    key = layout.title_key(title or "")
    if not key:
        return None
    named = [s.session_id for s in live if s.name and layout.title_key(s.name) == key]
    return named[0] if len(named) == 1 else None
