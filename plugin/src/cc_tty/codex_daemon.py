"""Requests to Codex's shared app server, over its control socket: JSON-RPC in a
WebSocket on a Unix socket."""

from __future__ import annotations

import base64
import json
import os
import socket
import struct
import time
from pathlib import Path
from types import TracebackType
from typing import Any

MAX_BYTES = 4_000_000
_CONTINUATION, _TEXT, _CLOSE, _PING, _PONG = 0, 1, 8, 9, 10


class Unavailable(OSError):
    """No daemon answers, or not as expected."""


class Refused(Unavailable):
    """The daemon answers, and refuses this one request."""


class Daemon:
    """One connection, all its requests sharing one deadline."""

    def __init__(self, home: Path, timeout: float) -> None:
        self.home = home
        self.deadline = time.monotonic() + timeout
        self.number = 0
        self.buffer = b""

    def __enter__(self) -> Daemon:
        self.socket = socket.socket(socket.AF_UNIX)
        try:
            # Resolved: a socket address holds about a hundred bytes.
            path = (
                self.home / "app-server-control" / "app-server-control.sock"
            ).resolve(strict=True)
            if path.stat().st_uid != os.getuid():
                raise Unavailable("the Codex daemon's socket belongs to someone else")
            self._limit()
            self.socket.connect(str(path))
            self._upgrade()
            self.request(
                "initialize",
                clientInfo={"name": "cc-tty", "version": "1"},
                capabilities={"experimentalApi": True},
            )
            self._send(_TEXT, b'{"method":"initialized"}')
        except (OSError, ValueError, RuntimeError) as error:
            self.socket.close()
            raise Unavailable(f"the Codex daemon does not answer: {error}") from None
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        value: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self.socket.close()

    def request(self, method: str, **params: Any) -> dict[str, Any]:
        self.number += 1
        number = self.number
        message = {"id": number, "method": method, "params": params}
        try:
            self._send(_TEXT, json.dumps(message).encode())
            while True:
                answer = json.loads(self._message())
                if not isinstance(answer, dict) or answer.get("id") != number:
                    continue
                if isinstance(result := answer.get("result"), dict):
                    return result
                raise Refused(f"the Codex daemon refused {method}")
        except (ValueError, RecursionError) as error:
            raise Unavailable(f"unreadable answer to {method}") from error

    def _limit(self) -> None:
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise Unavailable("the Codex daemon took too long")
        self.socket.settimeout(left)

    def _upgrade(self) -> None:
        key = base64.b64encode(os.urandom(16)).decode()
        self._limit()
        self.socket.sendall(
            "GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n".encode()
        )
        while b"\r\n\r\n" not in self.buffer:
            self._receive()
        head, self.buffer = self.buffer.split(b"\r\n\r\n", 1)
        if head.split(b" ", 2)[1:2] != [b"101"]:
            raise Unavailable("no WebSocket on the Codex daemon's socket")

    def _receive(self) -> None:
        self._limit()
        chunk = self.socket.recv(65536)
        if not chunk or len(self.buffer) + len(chunk) > MAX_BYTES:
            raise Unavailable("the Codex daemon closed the connection")
        self.buffer += chunk

    def _take(self, size: int) -> bytes:
        if size > MAX_BYTES:
            raise Unavailable("the Codex daemon's answer is too long")
        while len(self.buffer) < size:
            self._receive()
        data, self.buffer = self.buffer[:size], self.buffer[size:]
        return data

    def _send(self, opcode: int, data: bytes) -> None:
        size = len(data)
        if size < 126:
            head = struct.pack("!BB", 0x80 | opcode, 0x80 | size)
        elif size < 1 << 16:
            head = struct.pack("!BBH", 0x80 | opcode, 0x80 | 126, size)
        else:
            head = struct.pack("!BBQ", 0x80 | opcode, 0x80 | 127, size)
        mask = os.urandom(4)
        masked = bytes(byte ^ mask[i % 4] for i, byte in enumerate(data))
        self._limit()
        self.socket.sendall(head + mask + masked)

    def _message(self) -> bytes:
        parts: list[bytes] = []
        while True:
            first, second = self._take(2)
            size = second & 0x7F
            if size == 126:
                (size,) = struct.unpack("!H", self._take(2))
            elif size == 127:
                (size,) = struct.unpack("!Q", self._take(8))
            mask = self._take(4) if second & 0x80 else b""
            data = self._take(size)
            if mask:
                data = bytes(byte ^ mask[i % 4] for i, byte in enumerate(data))
            opcode = first & 0x0F
            if opcode == _PING:
                self._send(_PONG, data)
            elif opcode == _CLOSE:
                raise Unavailable("the Codex daemon closed the connection")
            elif opcode in (_CONTINUATION, _TEXT):
                parts.append(data)
                if sum(map(len, parts)) > MAX_BYTES:
                    raise Unavailable("the Codex daemon's answer is too long")
                if first & 0x80:
                    return b"".join(parts)
