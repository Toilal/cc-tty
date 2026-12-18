from __future__ import annotations

import shutil
import socket
import struct
import subprocess
import tempfile
import threading
from pathlib import Path

import pytest

from cc_tty import dbus, idle, procs


def _field(data: bytearray, code: int, signature: str, value: bytes) -> None:
    data.extend(b"\0" * (-len(data) % 8))
    data.extend(bytes([code, 1]) + signature.encode() + b"\0")
    if signature == "u":
        data.extend(b"\0" * (-len(data) % 4))
    data.extend(value)


def _reply(kind: int, serial: int, signature: str, body: bytes) -> bytes:
    fields = bytearray()
    _field(fields, 5, "u", struct.pack("<I", serial))
    if signature:
        _field(fields, 8, "g", bytes([len(signature)]) + signature.encode() + b"\0")
    if kind == 3:
        name = b"org.example.Error.Nope"
        _field(fields, 4, "s", struct.pack("<I", len(name)) + name + b"\0")
    message = bytearray(b"l" + bytes([kind, 0, 1]))
    message.extend(struct.pack("<III", len(body), 9000 + serial, len(fields)))
    message.extend(fields)
    message.extend(b"\0" * (-len(message) % 8))
    return bytes(message + body)


Answer = tuple[int, str, bytes]
# An answer that closes the connection instead.
HANG_UP = None


class FakeBus:
    """A session bus answering Hello, then each call from `answers`, by member: one
    answer for every call, or a list of them, one per call, in turn."""

    def __init__(
        self,
        path: Path,
        answers: dict[str, Answer | list[Answer | None]],
        auth_reply: bytes = b"OK 0123456789abcdef",
    ) -> None:
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(path))
        self.server.listen(1)
        self.answers = answers
        self.auth_reply = auth_reply
        self.calls: list[tuple[str, str, bytes]] = []
        self.connections = 0
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _answer(self, member: str) -> Answer | None:
        answers = self.answers[member]
        return answers.pop(0) if isinstance(answers, list) else answers

    def _serve(self) -> None:
        while True:
            peer, _ = self.server.accept()
            self.connections += 1
            with peer:
                self._converse(peer)

    def _converse(self, peer: socket.socket) -> None:
        reader = dbus.Connection.__new__(dbus.Connection)
        reader._sock, reader._buffer = peer, b""
        assert reader._line().startswith(b"\0AUTH EXTERNAL ")
        peer.sendall(self.auth_reply + b"\r\n")
        if not self.auth_reply.startswith(b"OK "):
            return
        assert reader._line() == b"BEGIN"
        while True:
            try:
                fixed = reader._read(16)
                reader._buffer = fixed + reader._buffer
                _, fields, body, _ = reader._message()
            except dbus.Error:
                return
            member = str(fields[3])
            serial = struct.unpack("<I", fixed[8:12])[0]
            self.calls.append((str(fields[6]), member, body))
            if member == "Hello":
                peer.sendall(_reply(2, serial, "s", struct.pack("<I", 4) + b":1.1\0"))
                # A signal in between, as the bus sends NameAcquired.
                peer.sendall(_reply(4, 0, "", b""))
                continue
            answer = self._answer(member)
            if answer is HANG_UP:
                return
            kind, signature, value = answer
            peer.sendall(_reply(kind, serial, signature, value))


@pytest.fixture
def bus(monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    # macOS's tmp_path outgrows the 104 bytes a Unix socket's path may take.
    short = Path(tempfile.mkdtemp(dir="/tmp"))
    path = short / "bus"

    def start(
        answers: dict[str, Answer | list[Answer | None]], **options: bytes
    ) -> FakeBus:
        fake = FakeBus(path, answers, **options)
        monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", f"unix:path={path},guid=x")
        return fake

    yield start
    shutil.rmtree(short, ignore_errors=True)


def test_a_call_answered_with_a_uint64(bus) -> None:  # type: ignore[no-untyped-def]
    fake = bus({"GetIdletime": (2, "t", struct.pack("<Q", 12058))})

    found = dbus.call_uint(
        "org.gnome.Mutter.IdleMonitor",
        "/org/gnome/Mutter/IdleMonitor/Core",
        "org.gnome.Mutter.IdleMonitor",
        "GetIdletime",
    )

    assert found == 12058
    assert [c[1] for c in fake.calls] == ["Hello", "GetIdletime"]
    assert fake.calls[1][0] == "org.gnome.Mutter.IdleMonitor"


def test_a_call_with_a_string_answered_with_a_uint32(bus) -> None:  # type: ignore[no-untyped-def]
    fake = bus({"GetConnectionUnixProcessID": (2, "u", struct.pack("<I", 6608))})

    found = dbus.call_uint(
        "org.freedesktop.DBus",
        "/org/freedesktop/DBus",
        "org.freedesktop.DBus",
        "GetConnectionUnixProcessID",
        "com.mitchellh.ghostty",
    )

    assert found == 6608
    body = fake.calls[1][2]
    assert body == struct.pack("<I", 21) + b"com.mitchellh.ghostty\0"


def test_an_error_reply_is_an_error(bus) -> None:  # type: ignore[no-untyped-def]
    bus({"GetConnectionUnixProcessID": (3, "", b"")})

    with pytest.raises(dbus.Error, match="Nope"):
        dbus.call_uint(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "GetConnectionUnixProcessID",
            "com.mitchellh.ghostty",
        )


def test_a_reply_of_structs_and_variants_is_decoded(bus) -> None:  # type: ignore[no-untyped-def]
    body = bytearray()
    entries = bytearray()
    for name, path in ((":1.9", "/a"), (":1.10", "/b/c")):
        dbus._pad(entries, 8)
        dbus._string(entries, name)
        dbus._string(entries, path)
    body.extend(struct.pack("<I", len(entries)))
    dbus._pad(body, 8)
    body.extend(entries)
    body.extend(b"\x01s\0")
    dbus._string(body, "✳ api")
    fake = bus({"Mixed": (2, "a(so)v", bytes(body))})

    reply = dbus.call(dbus.session_address(), "a.b", "/a", "a.b", "Mixed", "x", "y")

    assert reply == [[(":1.9", "/a"), (":1.10", "/b/c")], "✳ api"]
    assert fake.calls[1][2] == (
        struct.pack("<I", 1) + b"x\0\0\0" + struct.pack("<I", 1) + b"y\0"
    )


def test_no_idle_monitor_on_the_bus_means_no_idle_time_and_no_gdbus(  # type: ignore[no-untyped-def]
    bus, monkeypatch: pytest.MonkeyPatch
) -> None:
    bus({"GetIdletime": (3, "", b"")})
    monkeypatch.setattr(procs, "LINUX", True)
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **kw: pytest.fail("no gdbus expected")
    )

    assert idle.seconds() is None


def test_no_session_bus_is_an_error() -> None:
    with pytest.raises(dbus.Error, match="no session bus"):
        dbus.call_uint("a.b", "/a", "a.b", "C")


def test_without_an_address_the_bus_is_the_runtime_directory_socket(
    monkeypatch: pytest.MonkeyPatch,
    bus,  # type: ignore[no-untyped-def]
) -> None:
    fake = bus({"GetIdletime": IDLE_TIME})
    socket_path = Path(fake.server.getsockname())
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(socket_path.parent))

    assert dbus.session_address() == f"unix:path={socket_path}"
    assert _idle_time() == 12058
    assert fake.connections == 1


def test_the_address_of_the_environment_comes_first(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/user/1/bus")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))

    assert dbus.session_address() == "unix:path=/run/user/1/bus"


def test_a_runtime_directory_without_a_bus_socket_is_no_session_bus(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "bus").write_text("")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))

    with pytest.raises(dbus.Error, match="no session bus"):
        dbus.call_uint("a.b", "/a", "a.b", "C")


def test_addresses() -> None:
    assert dbus.socket_path("unix:path=/run/user/1/bus") == "/run/user/1/bus"
    assert dbus.socket_path("unix:abstract=/tmp/dbus-x,guid=1") == "\0/tmp/dbus-x"
    with pytest.raises(dbus.Error):
        dbus.socket_path("tcp:host=localhost,port=1")


IDLE_TIME = (2, "t", struct.pack("<Q", 12058))


def _idle_time() -> int:
    return dbus.call_uint(
        "org.gnome.Mutter.IdleMonitor",
        "/org/gnome/Mutter/IdleMonitor/Core",
        "org.gnome.Mutter.IdleMonitor",
        "GetIdletime",
    )


def test_the_kept_connection_serves_every_call(bus) -> None:  # type: ignore[no-untyped-def]
    fake = bus({"GetIdletime": IDLE_TIME})

    assert [_idle_time(), _idle_time()] == [12058, 12058]
    assert fake.connections == 1


def test_a_connection_the_bus_closed_is_opened_again_once(bus) -> None:  # type: ignore[no-untyped-def]
    fake = bus({"GetIdletime": [HANG_UP, IDLE_TIME]})

    assert _idle_time() == 12058
    assert [c[1] for c in fake.calls] == ["Hello", "GetIdletime"] * 2
    assert fake.connections == 2


def test_a_bus_that_closes_twice_is_an_error(bus) -> None:  # type: ignore[no-untyped-def]
    bus({"GetIdletime": [HANG_UP, HANG_UP]})

    with pytest.raises(dbus.Error, match="closed the connection"):
        _idle_time()
    assert dbus._connections == {}


def test_a_reply_cut_short_is_an_error(bus) -> None:  # type: ignore[no-untyped-def]
    bus({"GetIdletime": (2, "t", struct.pack("<I", 12058))})

    with pytest.raises(dbus.Error, match="unreadable reply"):
        _idle_time()


def test_a_reply_that_is_not_one_integer_is_refused(bus) -> None:  # type: ignore[no-untyped-def]
    bus({"GetIdletime": (2, "s", struct.pack("<I", 2) + b"no\0")})

    with pytest.raises(dbus.Refused, match="unexpected reply"):
        _idle_time()


def test_a_bus_that_rejects_the_authentication(bus) -> None:  # type: ignore[no-untyped-def]
    bus({}, auth_reply=b"REJECTED EXTERNAL")

    with pytest.raises(dbus.Error, match="refused the authentication"):
        _idle_time()
    assert dbus._connections == {}


def test_pending_on_private_connection():
    connection = dbus.Connection.__new__(dbus.Connection)
    connection._sock, peer = socket.socketpair()
    with connection._sock, peer:
        connection._buffer = b"signal"
        assert connection.pending()
        connection._buffer = b""
        assert not connection.pending()
        peer.sendall(b"signal")
        assert connection.pending()
        assert connection._read(6) == b"signal"
        peer.close()
        assert connection.pending()
