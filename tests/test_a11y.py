from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from cc_tty import dbus
from cc_tty.terminals.ghostty import a11y

GHOSTTY, OTHER, ROOT = ":1.2", ":1.1", a11y.ROOT


GENERIC, GROUP = 39, 99
LIST, TAB, BUTTON = a11y.ROLE_PAGE_TAB_LIST, a11y.ROLE_PAGE_TAB, a11y.ROLE_PUSH_BUTTON


class Tree:
    """Ghostty's accessible objects: each one's children, role and name."""

    def __init__(self) -> None:
        self.children: dict[str, list[str]] = {ROOT: []}
        self.roles: dict[str, int] = {}
        self.names: dict[str, str] = {}

    def add(self, path: str, role: int, name: str = "") -> str:
        parent = path.rpartition("/")[0] or ROOT
        self.children[parent].append(path)
        self.children[path] = []
        self.roles[path], self.names[path] = role, name
        return path

    def remove(self, path: str) -> None:
        self.children[path.rpartition("/")[0] or ROOT].remove(path)
        for gone in [p for p in self.children if f"{p}/".startswith(f"{path}/")]:
            del self.children[gone], self.roles[gone], self.names[gone]

    def window(self, path: str, title: str) -> None:
        self.add(path, 23, title)
        self.add(f"{path}/box", GENERIC)
        self.add(f"{path}/box/button", BUTTON)
        self.add(f"{path}/box/button/icon", GENERIC)

    def bar(self, path: str, *titles: str) -> None:
        """A window's tab bar: the pinned tabs' list, empty, then the others'."""
        self.add(path, GROUP)
        self.add(f"{path}/pinned", LIST)
        self.add(f"{path}/pinned/end", GROUP)
        self.add(f"{path}/tabs", LIST)
        for title in titles:
            self.tab(path, title)

    def tab(self, bar: str, title: str) -> None:
        entry = self.add(f"{bar}/tabs/{title}", GROUP)
        self.add(f"{entry}/tab", TAB, title)
        self.add(f"{entry}/tab/close", BUTTON)
        self.add(f"{bar}/tabs/{title}-separator", 50)


@pytest.fixture
def tree() -> Tree:
    tree = Tree()
    tree.window("/w1", "✳ api")
    tree.window("/w2", "✳ web")
    tree.bar("/w2/box/bar", "✳ web", "▶ web dev")
    return tree


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch, tree: Tree) -> list[tuple[str, str, str]]:
    asked: list[tuple[str, str, str]] = []

    def call(
        address: str, dest: str, path: str, interface: str, member: str, *args: str
    ) -> list[Any]:
        asked.append((dest, member, path))
        if member == "GetAddress":
            return ["unix:path=/a11y"]
        if member == "GetConnectionUnixProcessID":
            return [{OTHER: 10, GHOSTTY: 42}[args[0]]]
        if dest == a11y.REGISTRY:
            return [[(OTHER, ROOT), (GHOSTTY, ROOT)]]
        assert dest == GHOSTTY
        if member == "GetItems":
            return [[]]
        if path not in tree.children:
            raise dbus.Refused(member)
        if member == "GetChildren":
            return [[(GHOSTTY, child) for child in tree.children[path]]]
        if member == "GetRole":
            return [tree.roles[path]]
        if member == "Get":
            return [tree.names[path]]
        if member == "GetState":
            return [[1 << a11y.STATE_ACTIVE if path == "/w2" else 0, 0]]
        raise AssertionError(member)

    monkeypatch.setattr(dbus, "session_address", lambda: "unix:path=/session")
    monkeypatch.setattr(dbus, "call", call)
    return asked


def test_windows_and_their_tabs_in_order(calls: list[tuple[str, str, str]]) -> None:
    assert a11y.windows(42) == [
        {"title": "✳ api", "active": False, "tabs": []},
        {"title": "✳ web", "active": True, "tabs": ["✳ web", "▶ web dev"]},
    ]


def test_only_ghostty_is_asked_never_the_other_applications(
    calls: list[tuple[str, str, str]],
) -> None:
    a11y.windows(42)

    assert OTHER not in {dest for dest, _, _ in calls}


def test_the_tabs_are_read_only_when_asked(calls: list[tuple[str, str, str]]) -> None:
    assert [w["tabs"] for w in a11y.windows(42, with_tabs=False) or []] == [[], []]
    assert all(member != "GetRole" for _, member, _ in calls)


def test_the_cache_of_every_object_is_never_asked_for(
    calls: list[tuple[str, str, str]],
) -> None:
    a11y.windows(42)

    assert all(member != "GetItems" for _, member, _ in calls)


def _tabs() -> list[list[str]]:
    return [w["tabs"] for w in a11y.windows(42) or []]


def test_a_tab_bar_that_appears_is_read(
    calls: list[tuple[str, str, str]], tree: Tree
) -> None:
    assert _tabs()[0] == []

    tree.bar("/w1/box/bar", "✳ api", "◐ db")

    assert _tabs()[0] == ["✳ api", "◐ db"]


def test_a_tab_bar_hidden_then_shown_again_is_read(
    calls: list[tuple[str, str, str]], tree: Tree
) -> None:
    _tabs()
    shown = tree.children["/w2/box/bar/tabs"]
    tree.children["/w2/box"].remove("/w2/box/bar")
    tree.children["/w2/box/bar/tabs"] = []

    assert _tabs()[1] == []

    tree.children["/w2/box"].append("/w2/box/bar")
    tree.children["/w2/box/bar/tabs"] = shown

    assert _tabs()[1] == ["✳ web", "▶ web dev"]


def test_a_tab_bar_replaced_is_read(
    calls: list[tuple[str, str, str]], tree: Tree
) -> None:
    _tabs()
    tree.remove("/w2/box/bar")
    tree.bar("/w2/box/other", "◐ db", "✳ web")

    assert _tabs()[1] == ["◐ db", "✳ web"]


def test_tabs_opened_closed_and_moved_are_read(
    calls: list[tuple[str, str, str]], tree: Tree
) -> None:
    _tabs()
    tree.tab("/w2/box/bar", "◐ db")
    tree.remove("/w2/box/bar/tabs/✳ web")
    tree.children["/w2/box/bar/tabs"].reverse()

    assert _tabs()[1] == ["◐ db", "▶ web dev"]


def test_a_window_whose_tab_bar_is_known_is_not_walked_again(
    calls: list[tuple[str, str, str]],
) -> None:
    first = _tabs()
    calls.clear()

    assert _tabs() == first
    inside = {path for _, _, path in calls if path.startswith("/w2/")}
    assert inside
    assert all(path.startswith("/w2/box/bar/") for path in inside)
    assert all(member != "GetRole" for _, member, _ in calls)


def test_nothing_below_a_button_or_a_tab_is_visited(
    calls: list[tuple[str, str, str]],
) -> None:
    _tabs()

    visited = {path for _, member, path in calls if member == "GetChildren"}
    assert not any(path.endswith(("/button", "/tab")) for path in visited)


@pytest.mark.parametrize("with_tabs", [True, False])
def test_a_closed_window_is_forgotten(
    calls: list[tuple[str, str, str]], tree: Tree, with_tabs: bool
) -> None:
    _tabs()
    tree.remove("/w2")

    a11y.windows(42, with_tabs=with_tabs)

    assert set(a11y._seen) == {"/w1"}


def test_a_closed_tab_is_forgotten(
    calls: list[tuple[str, str, str]], tree: Tree
) -> None:
    _tabs()
    tree.remove("/w2/box/bar/tabs/▶ web dev")

    _tabs()

    assert not any("web dev/" in path for path in a11y._seen["/w2"].roles)


@pytest.mark.parametrize("refused", ["GetRole", "GetChildren"])
def test_an_object_gone_during_the_walk_is_passed_over(
    calls: list[tuple[str, str, str]],
    tree: Tree,
    monkeypatch: pytest.MonkeyPatch,
    refused: str,
) -> None:
    gone = tree.add("/w2/box/gone", GENERIC)
    tree.children["/w2/box"].reverse()
    answer = dbus.call

    def call(
        address: str, dest: str, path: str, interface: str, member: str, *args: str
    ) -> list[Any]:
        if (path, member) == (gone, refused):
            raise dbus.Refused(member)
        return answer(address, dest, path, interface, member, *args)

    monkeypatch.setattr(dbus, "call", call)

    assert _tabs()[1] == ["✳ web", "▶ web dev"]


def test_ghostty_is_found_once(calls: list[tuple[str, str, str]]) -> None:
    a11y.windows(42, with_tabs=False)
    calls.clear()

    a11y.windows(42, with_tabs=False)

    assert all(member != "GetConnectionUnixProcessID" for _, member, _ in calls)


def test_no_ghostty_on_the_bus_is_no_window(calls: list[tuple[str, str, str]]) -> None:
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
    windows = a11y.windows(42, with_tabs=False, confirm_active=True)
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
