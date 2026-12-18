"""Method calls on a D-Bus bus over one kept connection per bus, standard library
only: a process asking every second (the watcher) would otherwise start a `gdbus`
each time, and reading the accessibility bus needs no PyGObject.

Calls take string arguments only; replies are decoded whatever their signature.
"""

from __future__ import annotations

import os
import select
import socket
import struct
from pathlib import Path
from typing import Any

TIMEOUT = 2.0
_METHOD_CALL, _METHOD_RETURN, _ERROR = 1, 2, 3
_PATH, _INTERFACE, _MEMBER, _ERROR_NAME, _REPLY_SERIAL = 1, 2, 3, 4, 5
_DESTINATION, _SIGNATURE = 6, 8
_ALIGNMENT = dict.fromkeys("ygv", 1) | dict.fromkeys("nq", 2)
_ALIGNMENT |= dict.fromkeys("biusoah", 4) | dict.fromkeys("xtd({", 8)
_FIXED = {"y": "B", "n": "h", "q": "H", "i": "i", "u": "I", "b": "I"}
_FIXED |= {"x": "q", "t": "Q", "d": "d", "h": "I"}


class Error(Exception):
    """No bus, or a call it refused or did not answer."""


class Refused(Error):
    """The call reached its destination, which answered with an error."""


def _pad(data: bytearray, alignment: int) -> None:
    data.extend(b"\0" * (-len(data) % alignment))


def _string(data: bytearray, text: str) -> None:
    raw = text.encode()
    _pad(data, 4)
    data.extend(struct.pack("<I", len(raw)) + raw + b"\0")


def _field(data: bytearray, code: int, signature: str, value: str) -> None:
    _pad(data, 8)
    data.extend(bytes([code, 1]) + signature.encode() + b"\0")
    if signature == "g":
        data.extend(bytes([len(value)]) + value.encode() + b"\0")
    else:
        _string(data, value)


def _call_message(
    serial: int,
    destination: str,
    path: str,
    interface: str,
    member: str,
    args: tuple[str, ...],
) -> bytes:
    body = bytearray()
    for arg in args:
        _string(body, arg)
    fields = bytearray()
    _field(fields, _PATH, "o", path)
    _field(fields, _INTERFACE, "s", interface)
    _field(fields, _MEMBER, "s", member)
    _field(fields, _DESTINATION, "s", destination)
    if args:
        _field(fields, _SIGNATURE, "g", "s" * len(args))
    message = bytearray(b"l" + bytes([_METHOD_CALL, 0, 1]))
    message.extend(struct.pack("<III", len(body), serial, len(fields)) + fields)
    _pad(message, 8)
    return bytes(message + body)


def _type_end(signature: str, at: int) -> int:
    """Where the complete type starting at `signature[at]` ends."""
    code = signature[at]
    if code == "a":
        return _type_end(signature, at + 1)
    if code in "({":
        close = ")" if code == "(" else "}"
        at += 1
        while signature[at] != close:
            at = _type_end(signature, at)
        return at + 1
    return at + 1


def _types(signature: str) -> list[str]:
    found, at = [], 0
    while at < len(signature):
        end = _type_end(signature, at)
        found.append(signature[at:end])
        at = end
    return found


class _Reader:
    """Values out of a message body, aligned from its start (itself 8-aligned in
    the message)."""

    def __init__(self, data: bytes, order: str) -> None:
        self.data, self.order, self.at = data, order, 0

    def _align(self, code: str) -> None:
        self.at += -self.at % _ALIGNMENT[code]

    def _unpack(self, fmt: str) -> Any:
        (value,) = struct.unpack_from(self.order + fmt, self.data, self.at)
        self.at += struct.calcsize(fmt)
        return value

    def value(self, signature: str) -> Any:
        code = signature[0]
        self._align(code)
        if code in _FIXED:
            value = self._unpack(_FIXED[code])
            return bool(value) if code == "b" else value
        if code in "so":
            length = self._unpack("I")
            text = self.data[self.at : self.at + length].decode()
            self.at += length + 1
            return text
        if code == "g":
            length = self._unpack("B")
            text = self.data[self.at : self.at + length].decode()
            self.at += length + 1
            return text
        if code == "v":
            return self.value(self.value("g"))
        if code == "a":
            length = self._unpack("I")
            item = signature[1:]
            self._align(item[0])
            end, items = self.at + length, []
            while self.at < end:
                items.append(self.value(item))
            return items
        if code in "({":
            return tuple(self.value(t) for t in _types(signature[1:-1]))
        raise Error(f"cannot read a value of type {signature!r}")

    def values(self, signature: str) -> list[Any]:
        return [self.value(t) for t in _types(signature)]


def socket_path(address: str) -> str:
    for entry in address.split(";"):
        transport, _, options = entry.partition(":")
        if transport != "unix":
            continue
        values = dict(o.split("=", 1) for o in options.split(",") if "=" in o)
        if "path" in values:
            return values["path"]
        if "abstract" in values:
            return "\0" + values["abstract"]
    raise Error(f"no unix address in {address!r}")


class Connection:
    def __init__(self, address: str) -> None:
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.settimeout(TIMEOUT)
        self._buffer = b""
        self._serial = 0
        try:
            self._sock.connect(socket_path(address))
            self._sock.sendall(
                b"\0AUTH EXTERNAL " + str(os.getuid()).encode().hex().encode() + b"\r\n"
            )
            if not self._line().startswith(b"OK "):
                raise Error("the bus refused the authentication")
            self._sock.sendall(b"BEGIN\r\n")
            self.call("org.freedesktop.DBus", "/org/freedesktop/DBus",
                      "org.freedesktop.DBus", "Hello")  # fmt: skip
        except OSError as error:
            self.close()
            raise Error(str(error)) from error
        except Error:
            self.close()
            raise

    def close(self) -> None:
        self._sock.close()

    def pending(self) -> bool:
        """Is any data buffered, readable or the connection closed?"""
        poll = select.poll()
        poll.register(self._sock, select.POLLIN)
        return bool(self._buffer or poll.poll(0))

    def _read(self, size: int) -> bytes:
        while len(self._buffer) < size:
            chunk = self._sock.recv(65536)
            if not chunk:
                raise Error("the bus closed the connection")
            self._buffer += chunk
        data, self._buffer = self._buffer[:size], self._buffer[size:]
        return data

    def _line(self) -> bytes:
        while b"\r\n" not in self._buffer:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise Error("the bus closed the connection")
            self._buffer += chunk
        line, _, self._buffer = self._buffer.partition(b"\r\n")
        return line

    def _message(self) -> tuple[int, dict[int, Any], bytes, str]:
        """The next message: its type, header fields, body and byte order."""
        fixed = self._read(16)
        order = "<" if fixed[:1] == b"l" else ">"
        body_length, _, fields_length = struct.unpack(order + "III", fixed[4:16])
        fields_data = self._read(fields_length + (-(16 + fields_length) % 8))
        body = self._read(body_length)
        header = _Reader(fixed + fields_data, order)
        header.at = 12
        return fixed[1], dict(header.value("a(yv)")), body, order

    def call(
        self, destination: str, path: str, interface: str, member: str, *args: str
    ) -> list[Any]:
        """A method's reply, its values decoded."""
        self._serial += 1
        serial = self._serial
        message = _call_message(serial, destination, path, interface, member, args)
        try:
            self._sock.sendall(message)
            while True:
                kind, fields, body, order = self._message()
                if kind not in (_METHOD_RETURN, _ERROR):
                    continue
                if fields.get(_REPLY_SERIAL) != serial:
                    continue
                if kind == _ERROR:
                    raise Refused(f"{member}: {fields.get(_ERROR_NAME, 'error')}")
                return _Reader(body, order).values(fields.get(_SIGNATURE, ""))
        except OSError as error:
            raise Error(str(error)) from error
        except (struct.error, IndexError, UnicodeDecodeError) as error:
            raise Error(f"{member}: unreadable reply") from error


_connections: dict[str, Connection] = {}


def session_address() -> str:
    """The session bus's address: the environment's, else the socket systemd keeps
    at `$XDG_RUNTIME_DIR/bus`."""
    if address := os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        return address
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime and (bus := Path(runtime) / "bus").is_socket():
        return f"unix:path={bus}"
    raise Error("no session bus")


def call(
    address: str, destination: str, path: str, interface: str, member: str, *args: str
) -> list[Any]:
    """A call on the bus at `address`, over the connection this process keeps to it
    (opened again once after a failure)."""
    for attempt in (1, 2):
        connection = _connections.get(address)
        if connection is None:
            connection = _connections[address] = Connection(address)
        try:
            return connection.call(destination, path, interface, member, *args)
        except Refused:
            raise
        except Error:
            connection.close()
            del _connections[address]
            if attempt == 2:
                raise
    raise Error("unreachable")


def call_uint(
    destination: str, path: str, interface: str, member: str, *args: str
) -> int:
    """A call on the session bus answered with a single unsigned integer."""
    reply = call(session_address(), destination, path, interface, member, *args)
    if len(reply) != 1 or not isinstance(reply[0], int):
        raise Refused(f"{member}: unexpected reply {reply!r}")
    return int(reply[0])


def close_all() -> None:
    for connection in _connections.values():
        connection.close()
    _connections.clear()
