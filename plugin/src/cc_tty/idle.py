"""How long the user has touched neither keyboard nor mouse, on this desktop, and
the spells of idleness the watcher follows from it (`Activity`).

GNOME's Mutter tells it on Linux (`org.gnome.Mutter.IdleMonitor`, Wayland and X11),
IOKit's `HIDIdleTime` on macOS. Elsewhere it cannot be told.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager

from cc_tty import dbus, procs

TIMEOUT = 2.0
BURST_SECONDS = 1.0
_IDLE_MONITOR = "org.gnome.Mutter.IdleMonitor"
_IDLE_CORE = "/org/gnome/Mutter/IdleMonitor/Core"
_MUTTER = [
    "gdbus", "call", "--session", "--dest", _IDLE_MONITOR, "--object-path", _IDLE_CORE,
    "--method", f"{_IDLE_MONITOR}.GetIdletime",
]  # fmt: skip
_MUTTER_REPLY = re.compile(r"\(uint64 (\d+),\)")
_HID_IDLE = re.compile(r'"HIDIdleTime"\s*=\s*(\d+)')


def _output(argv: list[str]) -> str | None:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


@contextmanager
def watch_input() -> Iterator[Callable[[], bool]]:
    """Arm before sampling the desktop, then poll without a blocking query.

    Mutter unicasts WatchFired to the requesting connection and removes
    its watch on disconnect. Keep this socket private so any pending
    message or disconnect invalidates the observation.
    """
    with closing(dbus.Connection(dbus.session_address())) as bus:
        reply = bus.call(_IDLE_MONITOR, _IDLE_CORE, _IDLE_MONITOR, "AddUserActiveWatch")
        if len(reply) != 1 or not isinstance(reply[0], int) or reply[0] <= 0:
            raise dbus.Error("Mutter refused the input watch")
        yield bus.pending


def mutter_seconds() -> float:
    return (
        dbus.call_uint(_IDLE_MONITOR, _IDLE_CORE, _IDLE_MONITOR, "GetIdletime") / 1000
    )


def seconds() -> float | None:
    """Seconds since the last keyboard or mouse input, None when it cannot be told."""
    if procs.LINUX:
        try:
            return mutter_seconds()
        except dbus.Refused:
            # No idle monitor on this desktop: `gdbus` would get the same answer.
            return None
        except dbus.Error:
            pass
        found = _MUTTER_REPLY.search(_output(_MUTTER) or "")
        return int(found.group(1)) / 1000 if found else None
    found = _HID_IDLE.search(_output(["ioreg", "-c", "IOHIDSystem", "-d", "4"]) or "")
    return int(found.group(1)) / 1e9 if found else None


class Activity:
    """The user's input, from samples of the desktop's idle time (keyboard and mouse
    alike) and the keystrokes Claude sessions note. A key always ends an idle spell;
    other input only when seen again within `burst` seconds (a move, a scroll), so a
    mouse nudged or a desk bumped does not."""

    def __init__(self, burst: float = BURST_SECONDS) -> None:
        self.burst = burst
        self.last_input: float | None = None
        self.idle_since: float | None = None
        self.last_keystroke: float | None = None
        self._recent: list[float] = []

    def observe(
        self, now: float, idle_for: float, keystroke: float | None = None
    ) -> None:
        last = now - idle_for
        if self.last_input is None or self.idle_since is None:
            self.last_input = self.idle_since = last
            self.last_keystroke = keystroke
            return
        if keystroke is not None and keystroke != self.last_keystroke:
            self.last_keystroke = keystroke
            self.idle_since = max(self.idle_since, keystroke)
            self.last_input = max(self.last_input, keystroke)
        if last <= self.last_input + 0.05:
            return
        self.last_input = last
        self._recent = [t for t in self._recent if last - t <= self.burst] + [last]
        if len(self._recent) >= 2:
            self.idle_since = last

    def idle_for(self, now: float) -> float:
        return now - (self.idle_since if self.idle_since is not None else now)

    def input_after(self, moment: float) -> bool:
        """Any input, a lone event too, since `moment`."""
        return self.last_input is not None and self.last_input > moment
