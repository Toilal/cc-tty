"""Ghostty's windows as the accessibility tree (AT-SPI) shows them, on Linux, read
over the accessibility bus with cc-tty's own D-Bus client.

Ghostty has no D-Bus call listing its windows or tabs; the accessibility tree does,
in order (the order of its `/com/mitchellh/ghostty/window/N` objects). Only the
accessibility bus, its registry and Ghostty are asked: libatspi opens a direct
connection to every application it meets, which at-spi2-core before 2.62 never
releases, and gnome-shell then spends its frames on the dead ones.

Tabs are found walking down from each window, never with the `GetItems` of GTK's cache:
it describes a closed tab's page that is still alive too, whose missing parent
libadwaita does not check, and Ghostty logs two GLib errors a call.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from typing import Any

from cc_tty import dbus

ACCESSIBLE = "org.a11y.atspi.Accessible"
ROOT = "/org/a11y/atspi/accessible/root"
REGISTRY = "org.a11y.atspi.Registry"
PROPERTIES = "org.freedesktop.DBus.Properties"
BUS = "org.freedesktop.DBus"
ROLE_LABEL = 29
ROLE_PAGE_TAB = 37
ROLE_PAGE_TAB_LIST = 38
ROLE_PUSH_BUTTON = 43
ROLE_SEPARATOR = 50
ROLE_TOGGLE_BUTTON = 62
# No tab nor tab list is below these.
NOT_ENTERED = {ROLE_LABEL, ROLE_PUSH_BUTTON, ROLE_SEPARATOR, ROLE_TOGGLE_BUTTON}
STATE_ACTIVE = 1
MAX_DEPTH = 30

_address: str | None = None
_app: tuple[int, str] | None = None


@dataclass
class _Seen:
    """What a read of a window's tabs keeps for the next one: its tab lists, and the
    role of each object met, which never changes."""

    tab_lists: list[str] = field(default_factory=list)
    roles: dict[str, int] = field(default_factory=dict)


_seen: dict[str, _Seen] = {}


def _bus_address() -> str:
    global _address
    if _address is None:
        (_address,) = dbus.call(
            dbus.session_address(), "org.a11y.Bus", "/org/a11y/bus",
            "org.a11y.Bus", "GetAddress",
        )  # fmt: skip
    return _address


def _app_name(address: str, pid: int) -> str | None:
    """Ghostty's name on the accessibility bus, asked of the bus, not of each
    application the registry lists."""
    global _app
    if _app is not None and _app[0] == pid:
        return _app[1]
    (apps,) = dbus.call(address, REGISTRY, ROOT, ACCESSIBLE, "GetChildren")
    for name, _ in apps:
        try:
            owner = dbus.call(address, BUS, "/" + BUS.replace(".", "/"), BUS,
                              "GetConnectionUnixProcessID", name)  # fmt: skip
        except dbus.Refused:
            continue
        if owner == [pid]:
            _app = (pid, str(name))
            return _app[1]
    return None


def _tabs(address: str, app: str, window: str) -> list[str]:
    """A window's tab titles, in order. A window can have several tab lists (the pinned
    tabs', then the others'). Those the last read found are asked again; the window is
    walked when they hold no tab: its bar is hidden, gone or not there yet."""
    before = _seen.get(window, _Seen())
    now = _seen[window] = _Seen()

    def role(path: str) -> int:
        if path not in now.roles:
            known = before.roles.get(path)
            if known is None:
                (known,) = dbus.call(address, app, path, ACCESSIBLE, "GetRole")
            now.roles[path] = int(known)
        return now.roles[path]

    def find(wanted: int, path: str, depth: int = 0) -> Iterator[str]:
        try:
            (children,) = dbus.call(address, app, path, ACCESSIBLE, "GetChildren")
        except dbus.Refused:  # gone since its parent listed it
            return
        for _, child in children:
            try:
                found = role(child)
            except dbus.Refused:
                continue
            if found == wanted:
                yield child
            elif found not in NOT_ENTERED and depth < MAX_DEPTH:
                yield from find(wanted, child, depth + 1)

    def tabs() -> list[str]:
        return [tab for bar in now.tab_lists for tab in find(ROLE_PAGE_TAB, bar)]

    now.tab_lists = before.tab_lists
    found = tabs()
    if not found:
        now.tab_lists = list(find(ROLE_PAGE_TAB_LIST, window))
        found = tabs()
    return [_name(address, app, tab) for tab in found]


def _name(address: str, app: str, path: str) -> str:
    (name,) = dbus.call(address, app, path, PROPERTIES, "Get", ACCESSIBLE, "Name")
    return str(name)


def _active(address: str, name: str, path: str) -> bool:
    (state,) = dbus.call(address, name, path, ACCESSIBLE, "GetState")
    return bool(state) and bool(state[0] >> STATE_ACTIVE & 1)


def _active_frame(address: str, app: str) -> str:
    (frames,) = dbus.call(address, app, ROOT, ACCESSIBLE, "GetChildren")
    active = [path for name, path in frames if _active(address, name, path)]
    if len(active) != 1:
        raise dbus.Error("No unique active Ghostty window")
    return str(active[0])


@contextmanager
def watch_focus(pid: int | None) -> Iterator[Callable[[], bool]]:
    """Observe Ghostty losing focus without a late round trip to its windows.

    A private bus connection owns the registration and signal matches.
    Closing it releases them together, even after a partial setup.
    """
    address = _bus_address()
    app = _app_name(address, pid) if pid else None
    if not app:
        raise dbus.Error("Ghostty has no accessibility connection")
    frame = _active_frame(address, app)
    with closing(dbus.Connection(address)) as bus:
        bus.call(
            REGISTRY,
            "/org/a11y/atspi/registry",
            REGISTRY,
            "RegisterEvent",
            "window:deactivate",
        )
        for rule in (
            "interface='org.a11y.atspi.Event.Window',member='Deactivate'",
            "interface='org.a11y.atspi.Event.Object',member='StateChanged',arg0='active'",
            (
                "interface='org.a11y.atspi.Event.Object',member='PropertyChange',"
                f"arg0='accessible-name',path='{frame}'"
            ),
        ):
            bus.call(
                BUS,
                "/org/freedesktop/DBus",
                BUS,
                "AddMatch",
                f"type='signal',sender='{app}',{rule}",
            )
        # Setup calls consume signals received while awaiting their replies.
        # Revalidate on the ordinary connection so the private socket
        # retains every event from this observation through dispatch.
        if _active_frame(address, app) != frame:
            raise dbus.Error("Ghostty focus changed while subscribing")
        yield bus.pending


def _windows(pid: int, with_tabs: bool, confirm_active: bool) -> list[dict[str, Any]]:
    address = _bus_address()
    app = _app_name(address, pid)
    if app is None:
        return []
    (frames,) = dbus.call(address, app, ROOT, ACCESSIBLE, "GetChildren")
    for closed in _seen.keys() - {path for _, path in frames}:
        del _seen[closed]

    found = []
    for name, path in frames:
        title = _name(address, name, path)
        found.append(
            {
                "title": title,
                "active": _active(address, name, path),
                "tabs": _tabs(address, app, path) if with_tabs else [],
            }
        )
    if confirm_active:
        # A window visited early may have lost focus during the remaining
        # round trips. Finish the scan on the candidate itself.
        indices = [i for i, window in enumerate(found) if window["active"]]
        if len(indices) == 1 and indices[0] < len(found) - 1:
            window = found[indices[0]]
            name, path = frames[indices[0]]
            title = _name(address, name, path)
            window["active"] = window["title"] == title and _active(address, name, path)
    return found


def unreachable() -> str | None:
    """Why the accessibility bus cannot be reached, when its socket is gone: an
    accessibility bus started for another session bus in the same runtime directory
    takes the desktop's socket path, and removes the file as it stops. The desktop's
    bus runs on, out of reach of every process that was not yet connected to it."""
    try:
        path = dbus.socket_path(_bus_address())
    except dbus.Error:
        return None
    if path.startswith("\0") or os.path.exists(path):
        return None
    return (
        "the accessibility bus's socket is gone, removed by another accessibility "
        "bus started in the same runtime directory: log out and back in"
    )


def windows(
    pid: int, with_tabs: bool = True, confirm_active: bool = False
) -> list[dict[str, Any]] | None:
    """Ghostty's windows, `{"title", "active", "tabs"}` each, in creation order
    (`tabs` empty unless `with_tabs`); None where the tree cannot be read. With
    `confirm_active`, a window that lost the focus or changed title during the read
    is not active."""
    global _address, _app
    for _ in (1, 2):
        try:
            return _windows(pid, with_tabs, confirm_active)
        except dbus.Error:
            _address, _app = None, None
            _seen.clear()
    return None
