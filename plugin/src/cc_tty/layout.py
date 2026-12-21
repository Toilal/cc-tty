"""Where each session's tab is: snapshots of Ghostty's windows and tabs, to restore
interrupted sessions in their windows, in their order.

A snapshot lists, per window, the session ids of its tabs in order (panes of one tab
in a row). Tabs are matched to sessions by title: Claude Code shows the session's
name, else its conversation title, behind a status glyph; Codex what its configuration
lists (`codex_title`), its project alone at times, with no sign while idle. The
watcher takes them as it reads Ghostty's tabs, when they may have changed; without it,
the hooks do, in the background. A crash leaves the last ones on disk.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, TypeVar

from cc_tty import claude, codex_title, registry, runs, selfcmd, sessions, state

if TYPE_CHECKING:
    from cc_tty.terminals import Backend

KEEP_SNAPSHOTS = 50
MIN_INTERVAL_SECONDS = 20.0
_GLYPHS = re.compile(r"^[^\w~/.]+")

T = TypeVar("T")


@dataclass
class Snapshot:
    taken_at: float
    windows: list[list[str]]

    def session_ids(self) -> set[str]:
        return {sid for window in self.windows for sid in window}


def title_key(title: str) -> str:
    """A tab title without the glyph in front: Claude Code's status (✳, ◐…) or a
    command tab's ▶. A name is compared with a title through it too, since it may
    start with such characters itself (`[api]`, `#42-fix`)."""
    return _GLYPHS.sub("", title).strip()


def snapshots_dir() -> Path:
    return registry.state_dir() / "layouts"


def snapshots() -> list[Snapshot]:
    """Saved snapshots, newest first."""
    found = []
    for path in snapshots_dir().glob("*.json"):
        data = state.read_json(path)
        if data is None:
            continue
        try:
            found.append(Snapshot(float(data["taken_at"]), list(data["windows"])))
        except (ValueError, KeyError, TypeError) as error:
            state.rejected(path, repr(error))
    return sorted(found, key=lambda s: s.taken_at, reverse=True)


def _transcript_title(session: sessions.Session) -> str | None:
    path = claude.find_transcript(session.config_dir, session.session_id)
    return claude.transcript_title(path) if path else None


def tab_title(session: sessions.Session) -> str | None:
    """The title Claude Code gives a session's tab: its name, else its conversation
    title."""
    return session.name or _transcript_title(session)


def _drawing(shown: str, codex: dict[str, codex_title.Title]) -> list[str]:
    """The Codex tabs that may show this title, those that show nothing else alone
    when there are some."""
    found = [sid for sid, title in codex.items() if title.matches(shown)]
    return [sid for sid in found if codex[sid].whole] or found


def match(
    titles: Sequence[Sequence[str]],
    live: Sequence[sessions.Session],
    command_tabs: Sequence[runs.RunRecord] = (),
) -> list[list[str]]:
    """Session ids (`run:<id>` for command tabs) for the tab titles of each window;
    unknown or ambiguous titles and windows with none of them are left out."""
    codex = {s.session_id: s.title for s in live if s.title}
    drawn = {title: _drawing(title, codex) for window in titles for title in window}
    # A project's name can be the title of a shell too.
    times = Counter(sid for window in titles for t in window for sid in drawn[t])
    by_name: dict[str, list[str]] = {}
    for session in live:
        if session.name and not session.title:
            by_name.setdefault(title_key(session.name), []).append(session.session_id)
    for record in command_tabs:
        by_name.setdefault(title_key(record.name), []).append(record.key)
    by_title: dict[str, list[str]] | None = None

    def lookup(title: str) -> str | None:
        nonlocal by_title
        if found := drawn[title]:
            return found[0] if len(found) == 1 and times[found[0]] == 1 else None
        key = title_key(title)
        # Claude Code and command tabs always show a sign, a Codex none at times.
        if not key or (codex and key == title.strip()):
            return None
        ids = by_name.get(key)
        if ids is None:
            if by_title is None:
                by_title = {}
                # A named session's tab shows its name: only the others may show
                # their conversation's title.
                for session in live:
                    if session.name:
                        continue
                    if own := _transcript_title(session):
                        by_title.setdefault(title_key(own), []).append(
                            session.session_id
                        )
            ids = by_title.get(key)
        return ids[0] if ids and len(ids) == 1 else None

    windows = []
    for window in titles:
        ids = [sid for title in window if (sid := lookup(title))]
        if ids:
            windows.append(list(dict.fromkeys(ids)))
    return windows


def take(backend: Backend) -> Snapshot | None:
    """Snapshot the current layout; saved when it differs from the last one."""
    return record(backend.layout(), sessions.live())


def record(titles: list[list[str]], live: list[sessions.Session]) -> Snapshot | None:
    """Snapshot the layout read as `titles` (`Backend.layout`); saved when it
    differs from the last one."""
    windows = match(titles, live, runs.live("command"))
    if not windows:
        return None
    snapshot = Snapshot(time.time(), windows)
    saved = snapshots()
    if saved and saved[0].windows == windows:
        return saved[0]
    directory = snapshots_dir()
    state.write_json(directory / f"{time.time_ns()}.json", asdict(snapshot))
    for old in sorted(directory.glob("*.json"))[:-KEEP_SNAPSHOTS]:
        old.unlink(missing_ok=True)
    return snapshot


def _canonical(snapshot: Snapshot, aliases: dict[str, str]) -> Snapshot:
    """A tab may be known by both its command key and its thread ID."""
    seen: set[str] = set()
    windows = []
    for window in snapshot.windows:
        group = []
        for key in window:
            thread = aliases.get(key, key)
            if thread not in seen:
                group.append(thread)
                seen.add(thread)
        if group:
            windows.append(group)
    return Snapshot(snapshot.taken_at, windows)


def arrange(
    items: Sequence[T],
    session_id_of: Callable[[T], str],
    *,
    aliases: dict[str, str] | None = None,
) -> list[list[T]]:
    """Group `items` by the window their session was in and order them as its tabs,
    after the snapshot holding most of them (the newest on a tie). Items no snapshot
    knows follow, in their order, in the last group."""
    ids = {session_id_of(item) for item in items}
    saved = snapshots()
    if aliases:
        saved = [_canonical(snapshot, aliases) for snapshot in saved]
    best = max(
        saved,
        key=lambda s: (len(s.session_ids() & ids), s.taken_at),
        default=None,
    )
    if best is None or not best.session_ids() & ids:
        return [list(items)] if items else []
    by_id = {session_id_of(item): item for item in items}
    groups = [[by_id[sid] for sid in window if sid in by_id] for window in best.windows]
    groups = [g for g in groups if g]
    placed = {session_id_of(item) for group in groups for item in group}
    leftovers = [item for item in items if session_id_of(item) not in placed]
    if leftovers:
        groups[-1].extend(leftovers)
    return groups


def _stamp() -> Path:
    return registry.state_dir() / "layout.stamp"


def snapshot_soon(min_interval: float = MIN_INTERVAL_SECONDS) -> bool:
    """Start a snapshot in the background, unless one started less than
    `min_interval` seconds ago. Never waits for it: hooks call this."""
    stamp = _stamp()
    try:
        if time.time() - stamp.stat().st_mtime < min_interval:
            return False
    except OSError:
        pass
    state.touch(stamp)
    subprocess.Popen(
        selfcmd.argv("snapshot"),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=os.environ.copy(),
    )
    return True


def flatten(groups: Iterable[Sequence[T]]) -> list[T]:
    return [item for group in groups for item in group]
