"""Opt-in keyboard relay. Never retain terminal input outside the byte stream."""

from __future__ import annotations

import errno
import fcntl
import os
import pty
import select
import signal
import termios
import threading
import time
import tty
from collections.abc import Callable
from contextlib import ExitStack, suppress
from types import FrameType
from typing import Any

from cc_tty import bindings, procs, sessions, state, terminals

PASTE = b"\x1b[200~"
END = b"\x1b[201~"
KEYS = {b"\x1b[1;5" + k.encode(): k for k in "ABCDHF"}
PREFIXES = {seq[:i] for seq in KEYS for i in range(1, len(seq))}


class Input:
    def __init__(
        self, take: Callable[[str], bool], cancel: Callable[[], None] | None = None
    ):
        self.cancel = cancel
        self.take = take
        self.pending = b""
        self.pasting = False
        self.marker = b""
        self.deadline = 0.0

    def feed(self, chunk: bytes) -> bytes:
        out = bytearray()
        for byte in chunk:
            # Paste delimiters can span reads even beyond the Esc timeout.
            if byte == 27:
                self.marker = b"\x1b"
            elif self.marker:
                self.marker += bytes([byte])
                delimiter = END if self.pasting else PASTE
                # Codex enables terminal focus reports. Observe focus-out
                # even across reads and still pass the report to Codex.
                if self.marker == b"\x1b[O" and not self.pasting and self.cancel:
                    self.cancel()
                if self.marker == delimiter:
                    self.pasting = not self.pasting
                    self.marker = b""
                elif not delimiter.startswith(self.marker):
                    self.marker = b""
            if not self.pending and (byte != 27 or self.pasting):
                out.append(byte)
                continue
            self.pending += bytes([byte])
            if self.pending in PREFIXES:
                self.deadline = time.monotonic() + (
                    0.08 if len(self.pending) == 1 else 1.0
                )
                continue
            key = KEYS.get(self.pending)
            if not key or self.pasting or not self.take(key):
                if self.pending.endswith(b"\x1b"):
                    out.extend(self.pending[:-1])
                    self.pending = b"\x1b"
                    self.deadline = time.monotonic() + 0.08
                    continue
                out.extend(self.pending)
            self.pending = b""
        return bytes(out)

    def expire(self) -> bytes:
        if self.pending and time.monotonic() >= self.deadline:
            data, self.pending = self.pending, b""
            return data
        return b""


def destination(
    key: str, current: str, entries: list[list[str]], live: list[sessions.Session]
) -> sessions.Session | None:
    by_id = {s.session_id: s for s in live if s.in_supported_terminal}
    ids = [row[0] for row in entries]
    at = ids.index(current)
    if key in "HF":
        ordered = entries if key == "H" else entries[::-1]
    elif key == "D":
        ordered = entries[:at][::-1] + entries[at + 1 :][::-1]
    else:
        ordered = entries[at + 1 :] + entries[:at]
    wanted = {"A": "waiting", "B": "working"}.get(key)
    for sid, activity in ordered:
        if sid in by_id and (not wanted or wanted == activity):
            return by_id[sid] if sid != current else None
    return None


class Navigator:
    def __init__(self, token: str):
        self.token = token
        self.worker: threading.Thread | None = None

        self.generation = 0
        self.worker_generation = 0

    def cancel(self) -> None:
        self.generation += 1

    def take(self, key: str) -> bool:
        data = state.read_json(bindings.path(self.token))
        if (
            not isinstance(data, dict)
            or data.get("relay") != os.getpid()
            or not data.get("band")
        ):
            return False
        stamp = data.get("read")
        if (
            not isinstance(stamp, (float, int))
            or not 0 <= bindings.clock() - stamp < bindings.TTL
        ):
            return False
        # Coalesce repeats while the destination confirms its next display.
        if (
            self.worker_generation != self.generation
            or not self.worker
            or not self.worker.is_alive()
        ):
            self.worker_generation = self.generation
            self.worker = threading.Thread(
                target=self.move, args=(key, data, self.generation), daemon=True
            )
            self.worker.start()
        return True

    def move(self, key: str, data: dict[str, Any], generation: int) -> None:
        with suppress(Exception):
            live = sessions.live()
            current = next(
                s
                for s in live
                if s.launch == self.token and s.session_id == data["session"]
            )
            target = destination(key, current.session_id, data["band"], live)
            if target and bindings.displayed_until(current):

                def still_current() -> bool:
                    latest = state.read_json(bindings.path(self.token))
                    return bool(
                        isinstance(latest, dict)
                        and latest.get("band")
                        and latest.get("session") == current.session_id
                        and bindings.displayed_until(current)
                        and generation == self.generation
                    )

                terminals.backend().focus(target, still_current=still_current)


def resize(master: int) -> None:
    size = fcntl.ioctl(0, termios.TIOCGWINSZ, bytes(8))
    fcntl.ioctl(master, termios.TIOCSWINSZ, size)


def relay(pid: int, master: int, keys: Input, saved: list[Any]) -> int | None:
    os.set_blocking(master, False)
    pending = bytearray()
    while True:
        pending.extend(keys.expire())
        readers = [master] if len(pending) > 65536 else [master, 0]
        ready, writable, _ = select.select(
            readers, [master] if pending else [], [], 0.04 if keys.pending else 0.25
        )
        if master in ready:
            try:
                output = os.read(master, 65536)
            except OSError as exc:
                if exc.errno == errno.EIO:
                    return None
                raise
            if not output:
                return None
            while output:
                output = output[os.write(1, output) :]
        if 0 in ready:
            chunk = os.read(0, 8192)
            if not chunk:
                return None
            pending.extend(keys.feed(chunk))
        if writable:
            with suppress(BlockingIOError):
                del pending[: os.write(master, pending)]
        if master not in ready:
            child, status = os.waitpid(pid, os.WNOHANG | os.WUNTRACED)
            if child and os.WIFSTOPPED(status):
                if keys.cancel:
                    keys.cancel()
                termios.tcsetattr(0, termios.TCSANOW, saved)
                os.kill(os.getpid(), signal.SIGSTOP)
                tty.setraw(0, termios.TCSANOW)
                resize(master)
                os.killpg(pid, signal.SIGCONT)
            elif child:
                return status


def run(
    token: str, launch: dict[str, object], argv: list[str], env: dict[str, str]
) -> int:
    saved = termios.tcgetattr(0)
    pid, master = pty.fork()
    if pid == 0:
        try:
            root = os.getpid()
            launch.update(
                relay=launch["root"],
                relay_start=launch["start"],
                outer_tty=launch["tty"],
                root=root,
                start=procs.proc_start(root),
                tty=os.ttyname(0),
            )
            state.write_json(bindings.path(token), launch)
            os.execve(argv[0], argv, env)
        finally:
            os._exit(127)

    def forward(signum: int, frame: FrameType | None) -> None:
        if signum == signal.SIGWINCH:
            resize(master)
        else:
            with suppress(ProcessLookupError):
                os.killpg(pid, signum)

    status = None
    try:
        with ExitStack() as stack:
            stack.callback(os.close, master)
            for sig in (
                signal.SIGWINCH,
                signal.SIGINT,
                signal.SIGTERM,
                signal.SIGHUP,
                signal.SIGQUIT,
            ):
                stack.callback(signal.signal, sig, signal.signal(sig, forward))
            resize(master)
            stack.callback(termios.tcsetattr, 0, termios.TCSANOW, saved)
            tty.setraw(0, termios.TCSANOW)
            navigator = Navigator(token)
            status = relay(pid, master, Input(navigator.take, navigator.cancel), saved)
    finally:
        deadline = time.monotonic() + 1
        while status is None:
            child, result = os.waitpid(pid, os.WNOHANG)
            if child:
                status = result
                break
            if time.monotonic() >= deadline:
                with suppress(ProcessLookupError):
                    os.killpg(pid, signal.SIGKILL)
                _, status = os.waitpid(pid, 0)
                break
            time.sleep(0.01)
    code = os.waitstatus_to_exitcode(status)
    return code if code >= 0 else 128 - code
