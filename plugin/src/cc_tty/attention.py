"""Whether a session waits for its user, and the bell that says so on its tab.

A session is `working`, `waiting` (a question, a permission or a dialog to answer) or
`done` (its turn is over, it waits for a prompt), as Claude Code tells the mod
(`session.state`), which records it here (`cc-tty signal`), and as Codex's hooks tell.
The plugin's options reach a Codex session through their last value (`Options`).
Ringing its terminal's bell has Ghostty mark the tab (a 🔔 in its title, and the
window's urgency hint: `bell-features` `title` and `attention`, on by default)
until the user visits it.

The sessions waiting or done form the queue of the band (module `waiting`); a session
the user visited is `served` and leaves it until its state changes, whether they acted
there or not.
"""

from __future__ import annotations

import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cc_tty import agents, procs, registry, state

if TYPE_CHECKING:
    from cc_tty import codex_tabs, sessions

WORKING = "working"
WAITING = "waiting"
DONE = "done"
STATES = (WORKING, WAITING, DONE)

SETTING_ALL = "all"
SETTING_QUESTIONS = "questions"
SETTING_OFF = "off"
SETTINGS = (SETTING_ALL, SETTING_QUESTIONS, SETTING_OFF)
DEFAULT_AUTO_SWITCH = SETTING_OFF

DEFAULT_DELAY_SECONDS = 3.0
# The `hand_over` option: whether a session asks where work on another repository goes.
HAND_OVER_ASK = "ask"
HAND_OVER_MODES = (HAND_OVER_ASK, "terminal", "here")
# In a Codex session's record: which options were set for this session alone.
OWN_OPTIONS = "own_options"


@dataclass(frozen=True)
class Options:
    """The Claude plugin's options, as the last of its mods to speak had them."""

    notify: str = SETTING_ALL
    auto_switch: str = DEFAULT_AUTO_SWITCH
    delay: float = DEFAULT_DELAY_SECONDS
    hand_over: str = HAND_OVER_ASK


@dataclass
class Attention:
    state: str
    at: float = field(default_factory=time.time)
    auto_switch: str = DEFAULT_AUTO_SWITCH
    delay: float = DEFAULT_DELAY_SECONDS
    served: bool = False
    other: dict[str, Any] = field(default_factory=dict, repr=False)


def _dir() -> Path:
    return registry.state_dir() / "attention"


def _options_path() -> Path:
    return registry.state_dir() / "waiting" / "options.json"


def options() -> Options:
    path = _options_path()
    data = state.read_json(path)
    if data is None:
        return Options()
    try:
        notify = data["notify"]
        hand_over = data.get("hand_over")
        return Options(
            notify if notify in SETTINGS else SETTING_ALL,
            auto_switch_setting(data["auto_switch"]),
            float(data["delay"]),
            hand_over if hand_over in HAND_OVER_MODES else HAND_OVER_ASK,
        )
    except (ValueError, KeyError, TypeError) as error:
        state.rejected(path, f"not options: {error!r}")
        return Options()


def remember_options(
    notify: str | None,
    auto_switch: str | None,
    delay: float | None,
    hand_over: str | None = None,
) -> None:
    """A mod gives its options together. Without `notify`, they are those of one
    session, set by hand. Without `hand_over`, from a mod that does not give it, the
    one recorded stays."""
    if notify is None or auto_switch is None or delay is None:
        return
    known = options()
    mode = hand_over if hand_over in HAND_OVER_MODES else known.hand_over
    if (value := Options(notify, auto_switch, delay, mode)) != known:
        state.write_json(_options_path(), asdict(value))


def _path(session_id: str, pid: int | None = None) -> Path:
    if session_id.startswith(agents.CODEX_PREFIX):
        # The same thread can be attached in several tabs. Each tab
        # keeps its own turn, visit and switch preferences.
        if pid is None:
            shown = _shown(session_id)
            pid = shown.pid if shown else None
        return state.record_path(_dir() / "codex", f"{pid}_{session_id}")
    return state.record_path(_dir(), session_id)


def _shown(session_id: str, pid: int | None = None) -> codex_tabs.Shown | None:
    from cc_tty import codex_tabs

    return next(
        (
            s
            for s in codex_tabs.shown()
            if s.session_id == session_id and pid in (None, s.pid)
        ),
        None,
    )


def _save(session_id: str, attention: Attention) -> None:
    state.write_json(_path(session_id), state.as_data(attention))


def _parse(path: Path, data: Any) -> Attention | None:
    if data is None:
        return None
    try:
        # A thread can outlive its newest TUI and revert to an older
        # owner. Never carry the dead process's request to the survivor.
        if "codex_pid" in data and not procs.is_alive(
            int(data["codex_pid"]), data["codex_start"]
        ):
            return None
        found = Attention(
            state=str(data["state"]),
            at=float(data["at"]),
            auto_switch=auto_switch_setting(str(data.get("auto_switch", ""))),
            delay=float(data.get("delay", DEFAULT_DELAY_SECONDS)),
            served=bool(data.get("served", False)),
            other=state.other_keys(Attention, data),
        )
        if "codex_pid" in data:
            own, last = data.get(OWN_OPTIONS, []), options()
            if "auto_switch" not in own:
                found.auto_switch = last.auto_switch
            if "delay" not in own:
                found.delay = last.delay
        return found
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        state.rejected(path, f"not a state: {error!r}")
        return None


def record(
    session_id: str,
    state: str,
    auto_switch: str = DEFAULT_AUTO_SWITCH,
    delay: float = DEFAULT_DELAY_SECONDS,
) -> Attention:
    attention = Attention(state, auto_switch=auto_switch, delay=delay)
    _save(session_id, attention)
    return attention


def codex_event(
    key: str, pid: int, start: str, turn: str, value: str, *, new_turn: bool
) -> bool:
    """Observe the registered turn. Preserve per-session switch preferences
    and the queue order of unvisited approvals."""
    path = _path(key, pid)
    changed = False

    def change(data: Any) -> Any:
        nonlocal changed
        previous = _parse(path, data)
        item = Attention(value)
        if previous:
            # Another Stop hook can continue this turn after completion.
            same = previous.other.get("turn_id") == turn
            # PermissionRequest has no tool call ID. After a visit even
            # identical commands may require a new approval in this turn.
            repeated = previous.state == value and not (
                value == WAITING and previous.served
            )
            if same and (repeated or previous.state == "" or new_turn):
                return None
            if not same and not new_turn and previous.other.get("turn_id"):
                return None
            item.auto_switch = previous.auto_switch
            item.delay = previous.delay
            item.other = previous.other
        item.other.update(codex_pid=pid, codex_start=start, turn_id=turn)
        # Interruption clears the dot without queuing a completed turn.
        item.served = not value
        changed = True
        return state.as_data(item)

    state.update(path, change)
    return changed


def mark_served(
    session_id: str, seen: Attention | None = None, served: bool = True
) -> None:
    """Mark the session visited (or not); with `seen`, only while the state recorded
    is still that one, so that a state recorded since is left for the user."""
    if not state.is_id(session_id):
        return
    # The thread may have moved while its tab was being focused.
    path = _path(session_id, seen.other.get("codex_pid") if seen else None)

    def serve(data: Any) -> Any:
        found = _parse(path, data)
        if found is None or found.served == served:
            return None
        if seen is not None and (
            (found.state, found.at) != (seen.state, seen.at)
            or found.other.get("display_event") != seen.other.get("display_event")
        ):
            return None
        found.served = served
        return state.as_data(found)

    state.update(path, serve)


def set_options(
    session_id: str, auto_switch: str | None = None, delay: float | None = None
) -> None:
    """The session's `auto_switch` option and its delay as its mod has them now, or
    as asked for a Codex session alone, set in the record of its state, which keeps
    its state, its date and its visited mark. A session that recorded no state gets
    none."""
    if not state.is_id(session_id):
        return
    path = _path(session_id)

    def change(data: Any) -> Any:
        found = _parse(path, data)
        if found is None:
            return None
        if auto_switch is not None:
            found.auto_switch = auto_switch
        if delay is not None:
            found.delay = delay
        if "codex_pid" in found.other:
            given = {"auto_switch": auto_switch, "delay": delay}
            own = {name for name, value in given.items() if value is not None}
            found.other[OWN_OPTIONS] = sorted(
                own.union(found.other.get(OWN_OPTIONS, []))
            )
        changed = state.as_data(found)
        return changed if changed != data else None

    if path.exists():
        state.update(path, change)


def forget(session_id: str, pid: int | None = None) -> None:
    if state.is_id(session_id):
        _path(session_id, pid).unlink(missing_ok=True)


def recorded(session_id: str, pid: int | None = None) -> Attention | None:
    """The session's last state, None when it never recorded one (it started before
    the plugin was loaded)."""
    if not state.is_id(session_id):
        return None
    if session_id.startswith(agents.CODEX_PREFIX) and (
        shown := _shown(session_id, pid)
    ):
        return _codex(shown)
    path = _path(session_id, pid)
    return _parse(path, state.read_json(path))


def _codex(shown: codex_tabs.Shown) -> Attention | None:
    """The state of a Codex tab. The activity of a conversation the daemon runs is
    in the journal of its hooks, which know no tab."""
    path = _path(shown.session_id, shown.pid)
    if shown.shared:
        from cc_tty import shared_codex

        last = shared_codex.last_activity(shown.session_id)
        if last or path.exists():
            last = last or {"state": "", "since": time.time(), "order": None}
            display(
                shown.session_id,
                shown.pid,
                shown.start,
                last["state"],
                last["since"],
                last["order"],
                shown.opened_at,
            )
    return _parse(path, state.read_json(path))


def version(
    live: list[sessions.Session], source: str, target: str
) -> dict[Path, tuple[int, int]]:
    """Identify the records that can invalidate a pending shared move.

    Writers atomically replace files. Include new Claude records so a
    question from a newly opened tab can preempt an automatic return.
    """
    ignored = {s.session_id for s in live if not s.in_supported_terminal}
    paths = {p for p in _dir().glob("*.json") if p.stem not in ignored}
    for session in live:
        if session.session_id in (source, target) and state.is_id(session.session_id):
            paths.add(_path(session.session_id, session.pid))
    result = {}
    for path in paths:
        try:
            info = path.stat()
            result[path] = (info.st_ino, info.st_mtime_ns)
        except FileNotFoundError:
            continue
    return result


def all_recorded() -> dict[str, Attention]:
    found = {}
    for path in _dir().glob("*.json"):
        if not path.stem.startswith(agents.CODEX_PREFIX) and (
            item := recorded(path.stem)
        ):
            found[path.stem] = item
    from cc_tty import codex_tabs

    with procs.snapshot():
        for shown in codex_tabs.shown():
            if item := _codex(shown):
                found[shown.session_id] = item
    return found


def auto_switch_setting(value: str) -> str:
    """An `auto_switch` option's value, `off` when unset or unknown: a session
    whose option did not reach its record is never switched to or from."""
    return value if value in SETTINGS else DEFAULT_AUTO_SWITCH


def applies(state: str, value: str) -> bool:
    """Whether a `notify` or `auto_switch` setting covers a session in `state`."""
    if state == WAITING:
        return value in (SETTING_ALL, SETTING_QUESTIONS)
    return state == DONE and value == SETTING_ALL


def in_supported_terminal() -> bool:
    """Whether this process, a hook or the mod's command, runs in a Ghostty tab."""
    return procs.in_supported_terminal(
        os.environ.get("GHOSTTY_SURFACE_ID"), os.environ.get("TERM_PROGRAM")
    )


def ring(claude_pid: int) -> bool:
    """Ring the bell of the terminal the session's process draws in."""
    tty = procs.tty_of(claude_pid)
    if tty is None:
        return False
    try:
        fd = os.open(tty, os.O_WRONLY | os.O_NOCTTY | os.O_NONBLOCK)
    except OSError:
        return False
    try:
        os.write(fd, b"\a")
    except OSError:
        return False
    finally:
        os.close(fd)
    return True


def _event_at(seen: Attention) -> float:
    """When a Codex last asked or ended: an approval can keep the place of an earlier
    one in the queue."""
    return float(seen.other.get("event_at", seen.at))


def asked_for(seen: Attention, now: float) -> float:
    """How long the last approval a Codex asked for has been pending."""
    return now - _event_at(seen)


def has_rung(seen: Attention) -> bool:
    return bool(seen.other.get("rung") == _event_at(seen))


def rings(session_id: str, pid: int, seen: Attention) -> bool:
    """Whether the state `seen` of a Codex session has yet to ring its tab, which
    this call then counts as done."""
    if has_rung(seen):
        return False
    at = _event_at(seen)
    rung = False

    def change(data: Any) -> Any:
        nonlocal rung
        found = _parse(path, data)
        if found is None or (found.state, _event_at(found)) != (seen.state, at):
            return None
        if has_rung(found):
            return None
        found.other["rung"] = at
        rung = True
        return state.as_data(found)

    path = _path(session_id, pid)
    state.update(path, change)
    seen.other["rung"] = at
    return rung


def signal(
    session_id: str,
    state: str,
    *,
    bell: bool,
    auto_switch: str = DEFAULT_AUTO_SWITCH,
    delay: float = DEFAULT_DELAY_SECONDS,
    claude_pid: int | None = None,
) -> Attention:
    """Record the session's state and, when `bell`, ring its tab: the terminal of
    `claude_pid`, else of the Claude process this one runs under."""
    attention = record(session_id, state, auto_switch, delay)
    if bell and (
        claude_pid
        or (in_supported_terminal() and (claude_pid := procs.find_claude_pid()))
    ):
        ring(claude_pid)
    return attention


def prune(max_age_seconds: float) -> None:
    cutoff = time.time() - max_age_seconds
    for path in _dir().rglob("*.json"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            continue


def display(
    key: str,
    pid: int,
    start: str,
    value: str,
    since: float,
    event: int | None,
    opened_at: float = 0.0,
) -> bool:
    """Mirror folded activity once, preserving visits and switch preferences. What
    happened before the tab opened, at `opened_at`, waits for no visit."""
    path = _path(key, pid)
    changed = False

    def shows(item: Attention | None) -> bool:
        return (
            item is not None
            and item.state == value
            and item.other.get("display_event") == event
        )

    if shows(_parse(path, state.read_json(path))):
        return False

    def change(data: Any) -> Any:
        nonlocal changed
        item = _parse(path, data)
        if shows(item):
            return None
        item = item or Attention("", at=-1)
        # Keep the queue position of an unvisited approval.
        if item.state != WAITING or value != WAITING or item.served:
            item.at = since
        item.state = value
        item.served = not value or since < opened_at
        item.other.update(
            codex_pid=pid, codex_start=start, display_event=event, event_at=since
        )
        changed = True
        return state.as_data(item)

    state.update(path, change)
    return changed
