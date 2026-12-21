"""The watcher (`cc-tty watch`): one per machine, under a lock, looking at the
desktop every second while sessions run in Ghostty, restarting itself on new code
and giving way to a later version of cc-tty.
"""

from __future__ import annotations

import fcntl
import os
import re
import signal
import subprocess
import time
import traceback
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from cc_tty import (
    __version__,
    attention,
    bindings,
    codex,
    codex_turns,
    idle,
    layout,
    procs,
    selfcmd,
    sessions,
    state,
)
from cc_tty.waiting import files, moves, publications, roster

if TYPE_CHECKING:
    from cc_tty.terminals import Backend

COUNTDOWN_SECONDS = 5.0
RETURN_SECONDS = 30.0
CODE_CHECK_SECONDS = 5.0
TICK_SECONDS = 1.0
# Reading the idle time is a call on a kept D-Bus connection on Linux, a process
# elsewhere.
SAMPLES_PER_TICK = 4 if procs.LINUX else 1
# Off Linux the focused title costs a process: read at this pace while no session
# waits and no switch is under way, at every tick otherwise.
TITLE_REFRESH_SECONDS = 0.0 if procs.LINUX else 5.0
LIVE_REFRESH_SECONDS = 5.0
# Ghostty's tabs are walked again when the sessions or the focused terminal change
# (a tab opened or closed, the user moving between tabs and panes), else at this
# pace (a tab dragged elsewhere).
LAYOUT_REFRESH_SECONDS = 60.0
EMPTY_TICKS_BEFORE_EXIT = 3
# A desktop that cannot tell the idle time (no Mutter) is asked again this late.
IDLE_RETRY_SECONDS = 60.0
# Codex asks its hooks before it knows whether the approval needs its user.
APPROVAL_BELL_SECONDS = 2.0
FAILURES_BEFORE_GIVING_UP = 10
LONGEST_BACKOFF_SECONDS = 30.0
ANSWER_REACH_SECONDS = 10.0
# After a question is answered, the user is taken on once no input was seen for
# this long: keys still being typed must not land in the next session.
ANSWER_QUIET_SECONDS = 1.0
# Still at the keyboard this long after answering, the user stays.
ANSWER_STAY_SECONDS = 10.0
# How long a watcher started to take over waits for the lock, and a request to
# step down stands.
HAND_OVER_SECONDS = 10.0
LOCK_POLL_SECONDS = 0.1
# What ends the command line of the watchers up to 0.8.0, which record nothing of
# themselves and heed no request to step down.
_UNRECORDED_WATCHER = "from cc_tty.cli import main; sys.exit(main(['watch']))"
_VERSION = re.compile(r"\d+(?:\.\d+)*")


def _lock_path() -> Path:
    return files.state_dir() / "watch.lock"


@dataclass
class Seen:
    """One look at the desktop: the sessions and their states, the user's input,
    the terminal with the keyboard (`current`, the session it shows), the queue
    (`waiting`), the round's trail without the sessions gone (`gone_from_trail`
    when some were, for `publish` to write), and whether the switches are paused
    or walked by hand (`paused`)."""

    now: float
    live: list[sessions.Session]
    states: dict[str, attention.Attention]
    idle_known: bool
    idle_for: float
    last_input: float | None
    title: str | None
    current: str | None
    waiting: list[roster.Entry]
    trail: files.Trail | None
    paused: bool
    gone_from_trail: bool = False
    by_id: dict[str, sessions.Session] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        self.by_id = {s.session_id: s for s in self.live}

    def input_after(self, moment: float) -> bool:
        return self.last_input is not None and self.last_input > moment


@dataclass(frozen=True)
class Decision:
    """At most one of: a switch to announce, why to call the one announced off, the
    switch to carry out now. None of them: nothing to do."""

    announce: files.Pending | None = None
    call_off: str | None = None
    switch: files.Pending | None = None


UNMATCHED_TITLE_SECONDS = 60.0


class UnmatchedTitle:
    """Logs, once, a focused terminal whose title has led to no session for
    UNMATCHED_TITLE_SECONDS while sessions run in Ghostty: a shell, or titles that
    no longer show the sessions' names."""

    def __init__(self) -> None:
        self.since: float | None = None
        self.logged = False

    def note(self, seen: Seen) -> None:
        if (
            not seen.title
            or seen.current
            or not any(s.in_supported_terminal for s in seen.live)
        ):
            self.since = None
        elif self.since is None:
            self.since = seen.now
        elif not self.logged and seen.now - self.since >= UNMATCHED_TITLE_SECONDS:
            self.logged = True
            files.log_event(
                f"the focused terminal's title {seen.title!r} has matched no session "
                f"for {UNMATCHED_TITLE_SECONDS:g} s: `cc-tty doctor` tells which "
                "sessions match a tab"
            )


class Watcher:
    def __init__(self, backend: Backend) -> None:
        self.backend = backend
        self.unmatched_title = UnmatchedTitle()
        self.home: str | None = None
        self.pending: files.Pending | None = None
        self.answered: tuple[str, float] | None = None
        self.activity = _activity()
        self.idle_spell: float | None = None
        self.switched_while_idle = False
        self.empty_ticks = 0
        self.listed: list[tuple[str, str, str, bool]] | None = None
        self._live: list[sessions.Session] = []
        self._live_at = 0.0
        self.tabs = roster.Tabs.load()
        self.places: dict[str, int] = {}
        self._walked: tuple[float, frozenset[str], str] | None = None
        self.needs_idle = True
        self.idle_known = True
        self._idle_retry_at: float | None = None
        self._title: str | None = None
        self._title_at = float("-inf")

    def live(self, now: float) -> list[sessions.Session]:
        if now - self._live_at >= LIVE_REFRESH_SECONDS:
            self._live, self._live_at = sessions.live(), now
        return self._live

    def follow_tabs(
        self, now: float, title: str | None, live: list[sessions.Session]
    ) -> None:
        """Each session's place among Ghostty's tabs, for the `tabs` order, and the
        layout snapshot `restore` follows: walking every tab costs the
        accessibility tree a lot, so only when it may have changed."""
        ids = frozenset(s.session_id for s in live)
        focused = layout.title_key(title or "")
        if self._walked is not None:
            at, walked_ids, walked_focus = self._walked
            if (
                ids == walked_ids
                and focused == walked_focus
                and now - at < LAYOUT_REFRESH_SECONDS
            ):
                return
        titles = self.backend.layout()
        self._walked = (now, ids, focused)
        self.places = self.tabs.update(titles, live)
        try:
            layout.record(titles, live)
        except OSError as error:
            files.log_event(f"no layout snapshot: {error}")

    def _set_pending(self, pending: files.Pending | None, why: str = "") -> None:
        if pending == self.pending:
            return
        if pending is not None:
            files.log_event(f"announce {pending.kind} switch to {pending.to_name}")
        elif why:
            files.log_event(f"call off the switch to {self.pending.to_name}: {why}")  # type: ignore[union-attr]
        self.pending = pending
        files.write_pending(pending)

    def _back_from_answer(self, seen: Seen) -> None:
        answering = files.read_answering()
        if answering is None:
            self.answered = None
            return
        current, states, by_id, now = seen.current, seen.states, seen.by_id, seen.now
        if answering.target not in by_id or answering.origin not in by_id:
            files.write_answering(None)
            return
        if current == answering.target and not answering.reached:
            answering.reached = True
            files.write_answering(answering)
        if not answering.reached:
            if now - answering.at > ANSWER_REACH_SECONDS:
                files.write_answering(None)
            return
        if current not in (None, answering.target):
            files.write_answering(None)
            files.log_event("left the question for another session: no way back")
            return
        state = states.get(answering.target)
        if state is not None and state.state == attention.WAITING:
            self.answered = None
            return
        asked = by_id[answering.target]
        if self.answered is None or self.answered[0] != answering.target:
            if state is None or state.state != attention.WORKING:
                # Dismissed (Esc, "Chat about this"): the chain stops here, the user
                # stays to talk it over.
                files.write_answering(None)
                files.log_event(f"{asked.name}'s question dismissed: no way back")
                return
            self.answered = (answering.target, now)
        answered_at = self.answered[1]
        if now - answered_at > ANSWER_STAY_SECONDS:
            files.write_answering(None)
            files.log_event(f"still typing after answering {asked.name}: no way back")
            return
        if not _quiet(seen, answered_at) or files.paused_until() is not None:
            return

        def next_question(view: Seen) -> sessions.Session | None:
            others = [
                (s.at, sid)
                for sid, s in view.states.items()
                if s.state == attention.WAITING
                and sid in view.by_id
                and view.by_id[sid].in_supported_terminal
                and view.by_id[sid].agent != "codex"
                and sid not in (answering.target, answering.origin)
            ]
            return view.by_id[min(others)[1]] if others else None

        if following := next_question(seen):
            files.write_answering(None)
            if self.backend.focus(following):
                files.write_answering(
                    files.Answering(following.session_id, answering.origin, now)
                )
                files.log_event(
                    f"answered {asked.name}: on to {following.name}'s question"
                )
            return
        origin = by_id[answering.origin]
        retry = False

        def eligible(fresh: Seen) -> bool:
            nonlocal retry
            here = fresh.states.get(answering.target)
            if (
                not _quiet(fresh, answered_at)
                or here is None
                or here.state != attention.WORKING
                or files.read_answering() != answering
            ):
                return False
            # Another question took priority while confirmation was waiting.
            # Let the next tick follow it after checking quiet again.
            retry = next_question(fresh) is not None
            return not retry

        focused = self._confirmed_move(origin, answering.target, now, eligible)
        if origin.launch and not focused and not retry:
            # A concurrent publication can invalidate the whole observation.
            # Keep the chain for the next tick if a question arrived meanwhile.
            self._live_at = float("-inf")
            retry = next_question(self.observe(time.time())) is not None
        if not retry and files.read_answering() == answering:
            files.write_answering(None)
        if focused:
            files.log_event(f"answered {asked.name}: back to {origin.name}")

    def sample(self, now: float) -> bool:
        """Note the user's input since the last sample; False when the desktop
        cannot tell it, which it is then not asked again for IDLE_RETRY_SECONDS."""
        if self._idle_retry_at is not None and now < self._idle_retry_at:
            return False
        began = time.monotonic()
        keystroke = files.last_keystroke()
        raw = idle.seconds()
        if raw is None:
            if self._idle_retry_at is None:
                files.log_event("idle time unknown: no automatic switch")
            self._idle_retry_at = now + IDLE_RETRY_SECONDS
            return False
        self._idle_retry_at = None
        self.activity.observe(now + (time.monotonic() - began), raw, keystroke)
        return True

    def _focused_title(self, now: float, at_once: bool) -> str | None:
        if at_once or now - self._title_at >= TITLE_REFRESH_SECONDS:
            self._title, self._title_at = self.backend.focused_title(), now
        return self._title

    def observe(self, now: float) -> Seen:
        """Every read of one look at the desktop: the sessions and their states, the
        user's input, the terminal with the keyboard, the round's trail and the
        pause."""
        began = time.monotonic()
        live = self.live(now)
        states = attention.all_recorded()
        # A thread can move between terminals during the live-list cache
        # interval. Refresh before showing or focusing its new request.
        if any(
            s.agent == "codex"
            and (item := states.get(s.session_id))
            and item.other.get("codex_pid", s.pid) != s.pid
            for s in live
        ):
            self._live, self._live_at = sessions.live(), now
            live = self._live
        alive = {s.session_id for s in live}
        answering = files.read_answering() is not None
        # The user's input matters only to automatic switches and to the move that
        # follows an answer: without any, the desktop is not asked for it.
        self.needs_idle = (
            self.pending is not None
            or answering
            or any(
                state.auto_switch != attention.SETTING_OFF
                for sid, state in states.items()
                if sid in alive
            )
        )
        if not self.needs_idle:
            self.activity = _activity()
        on_disk = files.read_trail()
        trail = files.without_gone(on_disk, live) if on_disk is not None else None
        # Where the user is matters at once while a session waits for a visit or a
        # move is under way.
        title = self._focused_title(
            now,
            at_once=self.pending is not None
            or self.home is not None
            or answering
            or on_disk is not None
            or bool(roster.queue(live, states)),
        )
        current = roster.focused_session(title, live)
        # The idle time counts back from the moment it is read: taken as read at
        # `now`, after reads that took a while, one input would be placed too early,
        # and seen again, later, by the next sample.
        sampled_at = now + (time.monotonic() - began)
        self.idle_known = self.needs_idle and self.sample(sampled_at)
        last_input = self.activity.last_input
        if (self.pending or answering) and (
            stroke := files.last_keystroke()
        ) is not None:
            last_input = max(last_input or stroke, stroke)
        return Seen(
            now=now,
            live=live,
            states=states,
            idle_known=self.idle_known,
            idle_for=self.activity.idle_for(sampled_at),
            last_input=last_input,
            title=title,
            current=current,
            waiting=roster.queue(live, states, leaving_out=current),
            trail=trail,
            gone_from_trail=trail is not on_disk,
            paused=files.paused_until() is not None
            or files.by_hand_until() is not None,
        )

    def _heed_input(self, seen: Seen) -> None:
        """The switch announced called off by input, or when input cannot be told;
        a new idle spell, which allows a new switch."""
        if self.needs_idle and not seen.idle_known:
            self._set_pending(None, "idle time unknown")
        if self.pending and seen.input_after(self.pending.announced_at):
            self._set_pending(None, "keyboard or mouse input")
            self.switched_while_idle = True
        if self.activity.idle_since != self.idle_spell:
            if self.idle_spell is not None:
                self.switched_while_idle = False
            self.idle_spell = self.activity.idle_since

    def publish(self, seen: Seen) -> list[roster.Entry]:
        """What a look found, written for the others: the trail without the
        sessions gone, the tabs, the session reached marked as visited, and the
        band's list (`sessions.json`), which it returns."""
        if seen.gone_from_trail:
            files.write_trail(seen.trail)
        self.unmatched_title.note(seen)
        self.follow_tabs(seen.now, seen.title, seen.live)
        if seen.current and seen.current in seen.states:
            attention.mark_served(seen.current, seen.states[seen.current])
        listed_now = roster.roster(seen.live, seen.states, roster.order(), self.places)
        queued = {e.session.session_id for e in seen.waiting}
        listed = [
            (e.session.session_id, e.name, e.state, e.session.session_id in queued)
            for e in listed_now
        ]
        if listed != self.listed:
            self.listed = listed
            roster.write_roster(listed_now, queued)
        return listed_now

    def _ring(self, seen: Seen) -> None:
        """The bell of the Codex sessions, which have no mod to ring it."""
        notify = attention.options().notify
        for session in seen.live:
            state = seen.states.get(session.session_id)
            if (
                session.agent != "codex"
                or state is None
                or state.served
                or not attention.applies(state.state, "all")
                or (
                    state.state == attention.WAITING
                    and attention.asked_for(state, seen.now) < APPROVAL_BELL_SECONDS
                )
            ):
                continue
            covered = attention.applies(state.state, notify)
            # No hook tells that an approval is settled before its command ends, and
            # one that another hook takes time to decide can still reach the user.
            if (
                covered
                and state.state == attention.WAITING
                and not attention.has_rung(state)
                and codex_turns.asks(session) is False
            ):
                continue
            # One `notify` leaves silent must not ring later, once the option changes.
            if attention.rings(session.session_id, session.pid, state) and covered:
                attention.ring(session.pid)

    def tick(self, now: float) -> bool:
        """One look at the desktop; False once there is nothing left to watch."""
        # Ahead of the look: a switch called off changes whether it asks the idle
        # time.
        if reason := files.take_cancel():
            self._set_pending(None, reason)
            self.switched_while_idle = True
        seen = self.observe(now)
        self._heed_input(seen)
        if self.home and (self.home not in seen.by_id or seen.current == self.home):
            self.home = None
        self._ring(seen)
        listed = self.publish(seen)
        self._back_from_answer(seen)
        settled = not seen.waiting and self.home is None and self.pending is None
        if settled and seen.trail is not None:
            files.write_trail(None)
            files.log_event("nothing waits any more: the round is over")
        if not listed and settled:
            self.empty_ticks += 1
            return self.empty_ticks < EMPTY_TICKS_BEFORE_EXIT
        self.empty_ticks = 0
        decision = decide(seen, self.pending, self.home, self.switched_while_idle)
        if decision.call_off is not None:
            self._set_pending(None, decision.call_off)
        elif decision.announce is not None:
            self._set_pending(decision.announce)
        elif decision.switch is not None:
            self._switch(decision.switch, seen)
        return True

    def _confirmed_move(
        self,
        target: sessions.Session,
        source: str,
        since: float,
        eligible: Callable[[Seen], bool],
    ) -> bool:
        if not target.launch:
            return self.backend.focus(target)
        # Keep the watch armed through dispatch. Closing a kqueue must
        # not separate the final process check from presenting the tab.
        try:
            files.state_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
            directories = [
                files.state_dir(),
                bindings.directory(),
                state.state_dir() / "attention",
                state.state_dir() / "attention" / "codex",
            ]
            watch = publications.watch(directories)
            with procs.watch_process(target.pid) as alive, watch as changed:

                def allowed() -> str | None:
                    title = self._eligible_move(
                        target, source, since, eligible, changed
                    )
                    return title if title and alive() else None

                return self.backend.focus(target, allowed=allowed)
        except OSError:
            return False

    def _eligible_move(
        self,
        target: sessions.Session,
        source: str,
        since: float,
        eligible: Callable[[Seen], bool],
        changed: Callable[[], bool],
    ) -> str | None:
        """Require two independent observations to authorize the same move.

        The desktop, provider and watcher files cannot be read atomically.
        A change while waiting on one of them must survive a complete second
        read before presentation. Never retry a failed eligibility check.
        """
        started = time.monotonic()
        for _ in range(2):
            # Process inspection can block on macOS. Finish it before
            # sampling input and deciding which question has priority.
            if not codex.owns(target.pid, target.session_id):
                return None
            self._live_at = float("-inf")
            now = time.time()
            live = self.live(now)
            version = attention.version(live, source, target.session_id)
            fresh = self.observe(now)
            there = fresh.states.get(target.session_id)
            if (
                fresh.by_id.get(target.session_id) != target
                or fresh.current != source
                or fresh.paused
                or not fresh.idle_known
                or fresh.input_after(since)
                or self.activity.input_after(since)
                or there is None
                or there.state == attention.WAITING
                or not eligible(fresh)
                or bindings.displayed_until(target) is None
                or files.take_cancel()
                or (files.last_keystroke() or 0) > since
                or version != attention.version(live, source, target.session_id)
            ):
                return None
        # Parse the local records before the last desktop sample. The
        # files are atomically replaced. Recheck competing claims if
        # another client updates its display during the desktop query.
        records = _move_records()
        deadline = bindings.displayed_until(target)
        if not (
            deadline is not None
            and not files.take_cancel()
            and eligible(fresh)
            and files.paused_until() is None
            and files.by_hand_until() is None
            and (files.last_keystroke() or 0) <= since
            and self.sample(time.time())
            and not self.activity.input_after(since)
        ):
            return None
        # Treat competing publications as one observation. Each re-read
        # of the claims has to precede a fresh desktop and queue check.
        # Never extend the original lease while waiting for stable data.
        until = time.monotonic() + bindings.TTL
        while bindings.clock() < deadline and time.monotonic() < until:
            title = self.backend.focused_title()
            if not title or roster.focused_session(title, fresh.live) != source:
                return None
            changed()  # Discard earlier events. The scans account for them.
            current = _move_records()
            if records != current:
                if not _only_siblings_changed(records, current, target):
                    return None
                records = current
                if bindings.displayed_until(target) is None:
                    return None
            if (
                version != attention.version(live, source, target.session_id)
                or not self.sample(time.time())
                or self.activity.input_after(since)
                or not self.backend.source_active(title, started)
            ):
                return None
            if not changed():
                return title if bindings.clock() < deadline else None
        return None

    def _switch(self, pending: files.Pending, seen: Seen) -> None:
        target = seen.by_id[pending.to_session]
        if (
            target.agent == "codex"
            and not target.launch
            and attention.recorded(target.session_id, target.pid)
            != seen.states.get(target.session_id)
        ):
            self._set_pending(None, "Codex activity changed")
            return

        def eligible(fresh: Seen) -> bool:
            if pending.kind == files.RETURN and fresh.trail != files.read_trail():
                return False
            # Reuse the announcement rules, including the unattended return
            # from an unanswered question, with the original countdown.
            home = self.home if self.home in fresh.by_id else None
            proposed = decide(fresh, None, home, self.switched_while_idle).announce
            return (
                proposed is not None
                and proposed.from_session == pending.from_session
                and proposed.to_session == pending.to_session
                and proposed.kind == pending.kind
            )

        focused = self._confirmed_move(
            target, pending.from_session, pending.announced_at, eligible
        )
        self._set_pending(None)
        self.switched_while_idle = True
        if not focused:
            files.log_event(f"could not focus {pending.to_name}")
            return
        files.log_event(f"switched to {pending.to_name}")
        if pending.kind in (files.HOME, files.RETURN):
            self._went_back(pending, seen.now)
            return
        left = seen.by_id.get(pending.from_session)
        left_name = (left.name if left else None) or pending.from_session[:8]
        files.extend_trail(
            pending.from_session,
            left_name,
            pending.to_session,
            pending.to_name,
            seen.now,
        )
        attention.mark_served(pending.to_session, seen.states.get(pending.to_session))
        if self.home is None:
            self.home = pending.from_session

    def _went_back(self, pending: files.Pending, now: float) -> None:
        """Back where the round started, or the last switch undone: the session
        left goes back in the queue, ringing again when nobody visited it."""
        if pending.kind == files.HOME:
            self.home = None
        trail = files.read_trail()
        if trail is not None and pending.to_session in trail.sessions:
            index = trail.sessions.index(pending.to_session)
            files.write_trail(
                files.Trail(trail.sessions, trail.names, index, now, False)
            )
        if pending.kind == files.RETURN:
            moves.put_back(pending.from_session)
            left = next(
                (s for s in self._live if s.session_id == pending.from_session), None
            )
            if left is not None:
                attention.ring(left.pid)


def _move_records() -> dict[Path, tuple[int, int]]:
    """Include contenders for the same thread, plus user decisions."""
    paths = list(bindings.directory().glob("*.json"))
    paths.extend(
        files.state_dir() / name
        for name in (
            "keyboard",
            "cancel",
            "paused-until",
            "by-hand",
            "trail.json",
            "answering.json",
        )
    )
    records = {}
    for path in paths:
        with suppress(FileNotFoundError):
            info = path.stat()
            records[path] = info.st_ino, info.st_mtime_ns
    return records


def _only_siblings_changed(
    records: dict[Path, tuple[int, int]],
    current: dict[Path, tuple[int, int]],
    target: sessions.Session,
) -> bool:
    """Only a sibling publication can leave the pending move intact."""
    if not target.launch:
        return False
    selected = bindings.path(target.launch)
    return all(
        records.get(path) == current.get(path)
        for path in records.keys() | current.keys()
        if path == selected or path.parent != selected.parent
    )


def _activity() -> idle.Activity:
    """The user's input as this watcher samples it: input seen by two samples in a
    row counts as one burst however far apart the samples are."""
    return idle.Activity(max(idle.BURST_SECONDS, 2 * TICK_SECONDS / SAMPLES_PER_TICK))


def _quiet(seen: Seen, since: float) -> bool:
    """No input for ANSWER_QUIET_SECONDS. Where the desktop cannot tell the user's
    input, the keys the sessions' mods note stand for it, counted from `since` at
    the earliest."""
    known = [seen.last_input, files.last_keystroke()]
    if not seen.idle_known:
        known.append(since)
    last = max((t for t in known if t is not None), default=since)
    return seen.now - last >= ANSWER_QUIET_SECONDS


def _automatic(entry: roster.Entry, seen: Seen) -> bool:
    # PermissionRequest runs before other hooks have decided. Codex may
    # never show a dialog, so only a manual visit can follow that hint.
    if entry.session.agent == "codex" and entry.state == attention.WAITING:
        return False
    return attention.applies(
        entry.state, seen.states[entry.session.session_id].auto_switch
    )


def decide(
    seen: Seen,
    pending: files.Pending | None,
    home: str | None,
    switched_while_idle: bool,
) -> Decision:
    """What to do after a look: announce a switch (to the next session of the queue
    `auto_switch` lets the user be taken to, back to the session the last switch
    left, or home once the queue is empty), call the one announced off, or carry it
    out once its countdown ends. One switch per idle spell (`switched_while_idle`),
    none away from a question, none while paused."""
    settled = not seen.waiting and home is None and pending is None
    if not seen.idle_known or settled:
        return Decision()
    if seen.paused:
        return Decision(call_off="paused")
    if pending is not None:
        return _follow(seen, pending)
    if returning := _return_due(seen):
        return Decision(announce=returning)
    current = seen.current
    if switched_while_idle or current is None:
        return Decision()
    here = seen.states.get(current)
    if (
        here is None
        or here.auto_switch == attention.SETTING_OFF
        or here.state == attention.WAITING
        or seen.idle_for < here.delay
    ):
        return Decision()
    switchable = [e for e in seen.waiting if _automatic(e, seen)]
    now = seen.now
    if switchable:
        target = switchable[0]
        return Decision(
            announce=files.Pending(
                current,
                target.session.session_id,
                target.name,
                target.state,
                now,
                now + COUNTDOWN_SECONDS,
            )
        )
    if home and home != current and not _approval(seen, home):
        found = seen.by_id[home]
        name = found.name or found.session_id[:8]
        return Decision(
            announce=files.Pending(
                current, home, name, files.HOME, now, now + COUNTDOWN_SECONDS
            )
        )
    return Decision()


def _approval(seen: Seen, sid: str) -> bool:
    target = seen.by_id.get(sid)
    state = seen.states.get(sid)
    return bool(
        target
        and target.agent == "codex"
        and state
        and state.state == attention.WAITING
    )


def _follow(seen: Seen, pending: files.Pending) -> Decision:
    """The switch announced, called off once the user, its target or the target's
    wait is gone, carried out at its deadline."""
    if seen.current != pending.from_session:
        return Decision(call_off=f"focus now on {seen.title!r}")
    if _approval(seen, pending.to_session):
        return Decision(call_off="manual approval")
    if pending.to_session not in seen.by_id:
        return Decision(call_off="target gone")
    still_waits = pending.kind in (files.HOME, files.RETURN) or any(
        e.session.session_id == pending.to_session
        and (e.session.agent != "codex" or _automatic(e, seen))
        for e in seen.waiting
    )
    if not still_waits:
        return Decision(call_off="target no longer waits")
    if seen.now < pending.deadline:
        return Decision()
    return Decision(switch=pending)


def _return_due(seen: Seen) -> files.Pending | None:
    """The last switch, with nothing done since: undone, announced in time for its
    countdown to end RETURN_SECONDS after it."""
    trail = seen.trail
    if (
        trail is None
        or not trail.auto
        or trail.index == 0
        or _approval(seen, trail.sessions[trail.index - 1])
        or seen.current != trail.current
        or seen.input_after(trail.moved_at)
        or seen.now < trail.moved_at + RETURN_SECONDS - COUNTDOWN_SECONDS
    ):
        return None
    return files.Pending(
        trail.current,
        trail.sessions[trail.index - 1],
        trail.names[trail.index - 1],
        files.RETURN,
        seen.now,
        seen.now + COUNTDOWN_SECONDS,
    )


@contextmanager
def _watch_lock(wait: float = 0.0, shared: bool = False) -> Iterator[bool]:
    """The watcher's lock, tried for `wait` seconds; `shared` to ask whether a
    watcher holds it, which keeps no other process from asking the same."""
    how = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
    deadline = time.monotonic() + wait
    with state.open_append(_lock_path()) as lock:
        while True:
            try:
                fcntl.flock(lock, how | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    yield False
                    return
                time.sleep(LOCK_POLL_SECONDS)
        try:
            yield True
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def is_watching() -> bool:
    with _watch_lock(shared=True) as free:
        return not free


def version_key(version: str) -> tuple[int, ...]:
    """A version's numbers, to tell which of two releases is the later (`0.10.0`
    after `0.9.3`); none for a text that starts with no number, which sorts first."""
    found = _VERSION.match(version)
    return tuple(int(n) for n in found.group().split(".")) if found else ()


def gives_way(version: str, package: str, to_version: str, to_package: str) -> bool:
    """Whether a watcher of `version`, run from the folder `package`, gives way to
    cc-tty `to_version` in `to_package`: to a later version, and to its own
    version once its folder is gone (a plugin's version removed from the cache)."""
    mine, theirs = version_key(version), version_key(to_version)
    if mine != theirs:
        return mine < theirs
    return package != to_package and not Path(package).exists()


def _successor(now: float) -> str | None:
    """The version this watcher was asked to step down for, and does: a later one,
    asked recently enough for its own watcher to be waiting for the lock still. Any
    other request is dropped."""
    asked = files.read_step_down()
    if asked is None:
        return None
    if now - asked.at <= HAND_OVER_SECONDS:
        if gives_way(__version__, str(selfcmd.PACKAGE), asked.version, asked.package):
            return asked.version
        if version_key(asked.version) < version_key(__version__):
            files.log_event(f"asked to step down for version {asked.version}: refused")
    files.write_step_down(None)
    return None


def _code_stamp() -> float:
    """When cc-tty's code last changed on disk."""
    stamps = []
    for path in selfcmd.PACKAGE.rglob("*.py"):
        # An update replacing files as this runs.
        with suppress(OSError):
            stamps.append(path.stat().st_mtime)
    return max(stamps, default=0.0)


class _Failures:
    """The watcher's failed ticks in a row: each logged once while it repeats, its
    traceback kept, and the pause before the next tick."""

    def __init__(self) -> None:
        self.count = 0
        self.last: str | None = None

    def note(self, error: Exception) -> float:
        """Records a failure; the seconds to wait before the next tick."""
        self.count += 1
        frame = traceback.extract_tb(error.__traceback__)[-1]
        where = f"{Path(frame.filename).name}:{frame.lineno}"
        line = f"tick failed: {type(error).__name__}: {error} ({where})"
        with suppress(OSError):
            if line != self.last:
                files.log_event(line)
            files.write_error_log(error)
        self.last = line
        return float(min(2 ** (self.count - 1), LONGEST_BACKOFF_SECONDS))

    def clear(self) -> None:
        self.count, self.last = 0, None

    @property
    def too_many(self) -> bool:
        return self.count >= FAILURES_BEFORE_GIVING_UP


def _turn(watcher: Watcher) -> bool:
    """One tick, then the pause until the next (sampling the user's input
    meanwhile when switches need it); False once there is nothing left to watch."""
    if not watcher.tick(time.time()):
        return False
    if not watcher.needs_idle or not watcher.idle_known:
        time.sleep(TICK_SECONDS)
        return True
    pause = TICK_SECONDS / SAMPLES_PER_TICK
    for _ in range(SAMPLES_PER_TICK - 1):
        time.sleep(pause)
        if not watcher.sample(time.time()):
            break
    time.sleep(pause)
    return True


def watch(backend: Backend, wait: float = 0.0) -> None:
    """Run the watcher until the queue is empty or a later version asks for its
    place; returns when another runs, after waiting `wait` seconds for its lock.
    New code on disk (a change while developing) restarts it."""
    stamp = _code_stamp()
    renewed, ended = False, "stopped"
    with _watch_lock(wait) as mine:
        if not mine:
            return
        files.write_running(
            files.Running(
                __version__,
                str(selfcmd.PACKAGE),
                os.getpid(),
                procs.proc_start(os.getpid()),
            )
        )
        # Left by a watcher killed during a countdown.
        files.write_pending(None)
        files.trim_events()
        files.log_event(f"watcher {__version__} started")
        watcher = Watcher(backend)
        failures = _Failures()
        checked = time.time()
        successor = None
        try:
            while True:
                try:
                    if successor := _successor(time.time()):
                        ended = f"stepped down for version {successor}"
                        break
                    if not _turn(watcher):
                        break
                    if time.time() - checked >= CODE_CHECK_SECONDS:
                        checked = time.time()
                        found = _code_stamp()
                        if found != stamp:
                            # No file left: the folder of a plugin's version removed.
                            renewed = found > 0
                            ended = (
                                "restarted on new code"
                                if renewed
                                else "stopped: its code is gone"
                            )
                            break
                except Exception as error:
                    with suppress(Exception):
                        watcher._set_pending(None, "tick failed")
                    backoff = failures.note(error)
                    if failures.too_many:
                        files.log_event("watcher gave up")
                        break
                    time.sleep(backoff)
                    continue
                failures.clear()
        finally:
            files.write_pending(None)
            # The watcher taking over lists the sessions at its first look: the
            # bands keep the list meanwhile.
            if successor is None:
                roster.write_roster(None)
            files.write_running(None)
            files.log_event(f"watcher {ended}")
    if renewed:
        command = _command()
        os.execv(command[0], command)


def watch_codex() -> None:
    """Start the watcher for a Codex, whose daemon also serves clients that run in
    no terminal: there, a watcher would only end at once."""
    if is_watching() or procs.codex_clients():
        ensure_watching()


def _command() -> list[str]:
    return selfcmd.argv("watch", "--wait", f"{HAND_OVER_SECONDS:g}")


def _start() -> None:
    subprocess.Popen(
        _command(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def _same_state_dir(pid: int) -> bool:
    """Whether a process keeps its state where this one does (`state.state_dir`):
    one that does not holds another lock."""
    name = "XDG_STATE_HOME"
    if not (os.environ.get(name) or procs.environ_var(pid, name)):
        name = "HOME"
    return procs.environ_var(pid, name) == os.environ.get(name)


def _end_unrecorded() -> bool:
    """Ends the watchers that record nothing of themselves (0.8.0 and before, which
    heed no request), found by their command line; whether there was one."""
    ended = False
    for pid in procs.commands_ending(_UNRECORDED_WATCHER):
        if not _same_state_dir(pid):
            continue
        with suppress(OSError):
            os.kill(pid, signal.SIGTERM)
            ended = True
    return ended


def ensure_watching() -> None:
    """Start the watcher in the background unless one runs. One of an earlier
    version, or of this version in a folder since removed, is replaced: asked to
    step down while the one started here waits for its lock, so that at no time two
    run. A later one is left alone. Never waits."""
    if not is_watching():
        _start()
        return
    running = files.read_running()
    if running is None or not procs.is_alive(running.pid, running.start):
        # The lock is held by a watcher without a record: one of a version that
        # wrote none, else one that is about to write its own.
        if _end_unrecorded():
            _start()
        return
    here = str(selfcmd.PACKAGE)
    if not gives_way(running.version, running.package, __version__, here):
        return
    now = time.time()
    asked = files.read_step_down()
    if (
        asked is not None
        and now - asked.at <= HAND_OVER_SECONDS
        and not gives_way(asked.version, asked.package, __version__, here)
    ):
        # A watcher of this version or a later one is already waiting for the lock.
        return
    files.write_step_down(files.StepDown(__version__, here, now))
    _start()
