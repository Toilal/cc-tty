from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from cc_tty import dbus
from cc_tty.terminals.ghostty import a11y

GHOSTTY, OTHER, ROOT = ":1.2", ":1.1", a11y.ROOT


def _item(path: str, parent: str, index: int, role: int, name: str) -> tuple:
    return (
        (GHOSTTY, path), (GHOSTTY, ROOT), (GHOSTTY, parent), index, 0,
        [a11y.ACCESSIBLE], name, role, "", [0, 0],
    )  # fmt: skip


# The cache leaves out the first of w2's tabs: its bar is asked for them.
ITEMS = [
    _item("/w2/box", "/w2", 0, 39, ""),
    _item("/w2/box/bar", "/w2/box", 0, a11y.ROLE_PAGE_TAB_LIST, ""),
    _item("/w1/tab", "/w1", 0, a11y.ROLE_PAGE_TAB, "✳ api"),
    _item("/w2/box/bar/b", "/w2/box/bar", 2, 99, ""),
    _item("/w2/box/bar/b/tab", "/w2/box/bar/b", 0, a11y.ROLE_PAGE_TAB, "▶ web dev"),
    _item("/w1", ROOT, 0, 23, "✳ api"),
    _item("/w2", ROOT, 1, 23, "✳ web"),
]
BAR = {
    "/w2/box/bar": ["/w2/box/bar/a", "/w2/box/bar/sep", "/w2/box/bar/b"],
    "/w2/box/bar/a": ["/w2/box/bar/a/tab"],
    "/w2/box/bar/sep": [],
    "/w2/box/bar/b": ["/w2/box/bar/b/tab"],
}
ROLES = {
    "/w2/box/bar/a/tab": a11y.ROLE_PAGE_TAB,
    "/w2/box/bar/b/tab": a11y.ROLE_PAGE_TAB,
}
NAMES = {
    "/w1": "✳ api",
    "/w2": "✳ web",
    "/w2/box/bar/a/tab": "✳ web",
    "/w2/box/bar/b/tab": "▶ web dev",
}


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    asked: list[tuple[str, str]] = []

    def call(
        address: str, dest: str, path: str, interface: str, member: str, *args: str
    ) -> list[Any]:
        asked.append((dest, member))
        if member == "GetAddress":
            return ["unix:path=/a11y"]
        if member == "GetConnectionUnixProcessID":
            return [{OTHER: 10, GHOSTTY: 42}[args[0]]]
        if dest == a11y.REGISTRY:
            return [[(OTHER, ROOT), (GHOSTTY, ROOT)]]
        assert dest == GHOSTTY
        if member == "GetChildren" and path == ROOT:
            return [[(GHOSTTY, "/w1"), (GHOSTTY, "/w2")]]
        if member == "GetChildren":
            return [[(GHOSTTY, child) for child in BAR[path]]]
        if member == "GetRole":
            return [ROLES.get(path, 99)]
        if member == "Get":
            return [NAMES[path]]
        if member == "GetState":
            return [[1 << a11y.STATE_ACTIVE if path == "/w2" else 0, 0]]
        if member == "GetItems":
            return [ITEMS]
        raise AssertionError(member)

    monkeypatch.setattr(dbus, "session_address", lambda: "unix:path=/session")
    monkeypatch.setattr(dbus, "call", call)
    return asked


def test_windows_and_their_tabs_in_order(calls: list[tuple[str, str]]) -> None:
    assert a11y.windows(42) == [
        {"title": "✳ api", "active": False, "tabs": ["✳ api"]},
        {"title": "✳ web", "active": True, "tabs": ["✳ web", "▶ web dev"]},
    ]


def test_only_ghostty_is_asked_never_the_other_applications(
    calls: list[tuple[str, str]],
) -> None:
    a11y.windows(42)

    assert OTHER not in {dest for dest, _ in calls}


def test_the_tabs_are_read_only_when_asked(calls: list[tuple[str, str]]) -> None:
    assert [w["tabs"] for w in a11y.windows(42, with_tabs=False) or []] == [[], []]
    assert all(member != "GetItems" for _, member in calls)


def test_ghostty_is_found_once(calls: list[tuple[str, str]]) -> None:
    a11y.windows(42, with_tabs=False)
    calls.clear()

    a11y.windows(42, with_tabs=False)

    assert all(member != "GetConnectionUnixProcessID" for _, member in calls)


def test_no_ghostty_on_the_bus_is_no_window(calls: list[tuple[str, str]]) -> None:
    assert a11y.windows(7) == []


def test_no_accessibility_bus_is_none(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: str) -> list[Any]:
        raise dbus.Error("no bus")

    monkeypatch.setattr(dbus, "session_address", lambda: "unix:path=/session")
    monkeypatch.setattr(dbus, "call", fail)

    assert a11y.windows(42) is None


def _bus_at(monkeypatch: pytest.MonkeyPatch, address: str) -> None:
    def call(*args: str) -> list[Any]:
        assert args[4] == "GetAddress"
        return [address]

    monkeypatch.setattr(dbus, "session_address", lambda: "unix:path=/session")
    monkeypatch.setattr(dbus, "call", call)


def test_a_socket_gone_is_told(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _bus_at(monkeypatch, f"unix:path={tmp_path / 'at-spi' / 'bus'},guid=1")

    assert "log out and back in" in (a11y.unreachable() or "")


@pytest.mark.parametrize("abstract", [False, True])
def test_a_socket_there_is_no_reason(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, abstract: bool
) -> None:
    (tmp_path / "bus").touch()
    kind = "abstract=/tmp/a11y" if abstract else f"path={tmp_path / 'bus'}"
    _bus_at(monkeypatch, f"unix:{kind},guid=1")

    assert a11y.unreachable() is None


def test_no_accessibility_service_is_no_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*args: str) -> list[Any]:
        raise dbus.Error("no bus")

    monkeypatch.setattr(dbus, "session_address", lambda: "unix:path=/session")
    monkeypatch.setattr(dbus, "call", fail)

    assert a11y.unreachable() is None


@pytest.mark.parametrize("event", ["quiet", "lost", "renamed"])
def test_focus_during_window_scan(calls, monkeypatch, event):
    original = dbus.call
    scanned = False

    def call(address, dest, path, interface, member, *args):
        nonlocal scanned
        if path == "/w2":
            scanned = True
        if member == "GetState":
            active = path == "/w1" and not (scanned and event == "lost")
            return [[int(active) << a11y.STATE_ACTIVE, 0]]
        if path == "/w1" and member == "Get" and scanned and event == "renamed":
            return ["another tab"]
        return original(address, dest, path, interface, member, *args)

    monkeypatch.setattr(dbus, "call", call)
    windows = a11y.windows(42, with_tabs=False)
    assert [w["title"] for w in windows if w["active"]] == (
        ["✳ api"] if event == "quiet" else []
    )


@pytest.mark.parametrize(
    "event", ["quiet", "deactivate", "failure", "switched", "lost", "ambiguous"]
)
def test_focus_watch(calls, monkeypatch, event):
    closed = []
    matches = []
    original = dbus.call

    def call(address, dest, path, interface, member, *args):
        if member == "GetState" and len(matches) == 4:
            if event == "switched":
                return [[int(path == "/w1") << a11y.STATE_ACTIVE, 0]]
            if event in ("lost", "ambiguous"):
                return [[int(event == "ambiguous") << a11y.STATE_ACTIVE, 0]]
        return original(address, dest, path, interface, member, *args)

    monkeypatch.setattr(dbus, "call", call)

    class Bus:
        def __init__(self, address):
            assert address == "unix:path=/a11y"

        def call(self, *args):
            matches.append(args[-1])
            if event == "failure" and len(matches) == 2:
                raise dbus.Error("subscription refused")

        def pending(self):
            return event == "deactivate"

        def close(self):
            closed.append(True)

    monkeypatch.setattr(dbus, "Connection", Bus)
    if event in ("failure", "switched", "lost", "ambiguous"):
        with pytest.raises(dbus.Error), a11y.watch_focus(42):
            pytest.fail("invalid focus watch should abort")
    else:
        with a11y.watch_focus(42) as lost_focus:
            assert lost_focus() == (event == "deactivate")
        assert matches[0] == "window:deactivate"
        assert "Deactivate" in matches[1]
        assert "arg0='active'" in matches[2]
        assert "arg0='accessible-name'" in matches[3]
        assert "path='/w2'" in matches[3]
    assert closed == [True]
