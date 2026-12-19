from __future__ import annotations

import fcntl
import os
import select
import signal
import struct
import subprocess
import sys
import termios
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from cc_tty import codex_keys as keys
from cc_tty import procs


def test_navigation_order():
    entries = [
        ["a", "waiting"],
        ["b", "working"],
        ["x", "waiting"],
        ["c", "done"],
        ["d", "working"],
    ]
    live = [SimpleNamespace(session_id=k, in_supported_terminal=True) for k in "dcba"]
    for current, expected in [("a", "-bbd-d"), ("d", "abaca-"), ("c", "addbad")]:
        for key, want in zip("ABCDHF", expected):
            chosen = keys.destination(key, current, entries, live)
            assert (chosen.session_id if chosen else "-") == want


def test_key_stream():
    calls = []

    def take(key):
        calls.append(key)
        return True

    parser = keys.Input(take)
    seq = b"\x1b[1;5D"
    assert parser.feed(seq[:2]) == b""
    assert parser.feed(seq[2:] + seq * 3 + b"abc\x1b[1;6D") == b"abc\x1b[1;6D"
    assert calls == list("DDDD")
    raw = keys.PASTE + seq + b"hello" + keys.END
    echoed = bytearray()
    for b in raw:
        echoed.extend(parser.feed(bytes([b])))
        parser.deadline = 0
        echoed.extend(parser.expire())
    assert echoed == raw
    assert parser.feed(seq) == b""
    assert calls == list("DDDDD")
    assert keys.Input(lambda _: False).feed(seq) == seq


def test_managed_daemon(monkeypatch):
    monkeypatch.setattr(
        procs,
        "_codex_parent",
        lambda: (
            88,
            "start",
            [
                "app-server",
                "--remote-control",
                "--listen",
                "unix://",
                "--managed-daemon",
            ],
        ),
    )
    assert procs.codex_server() == "88:start"


PROBE = """
import os,sys,termios
from cc_tty import codex_keys
attrs=termios.tcgetattr(0)
code=codex_keys.run('a'*32,dict(root=os.getpid(),start='start',tty=os.ttyname(0)),sys.argv[1:],os.environ.copy())
assert attrs==termios.tcgetattr(0)
sys.exit(code)
"""
CLIENT = """
import os,signal,tty
tty.setraw(0)
def size(*args): print("size",os.get_terminal_size(0).columns,flush=True)
signal.signal(signal.SIGWINCH,size)
signal.signal(signal.SIGINT,lambda *_:exit(23))
print('ready',flush=True)
assert os.read(0,32)==b'draft'
print('received',flush=True)
signal.pause()
"""


@pytest.mark.spawns
@pytest.mark.parametrize("failure", [True, False])
def test_nested_pty(failure):
    master, slave = os.openpty()
    env = {**os.environ, "PYTHONPATH": str(Path(keys.__file__).parents[1])}
    args = ["/nonexistent/cc-tty-test"] if failure else [sys.executable, "-c", CLIENT]
    try:
        with subprocess.Popen(
            [sys.executable, "-c", PROBE, *args],
            stdin=slave,
            stdout=slave,
            stderr=subprocess.PIPE,
            env=env,
        ) as proc:
            try:

                def expect(marker):
                    seen = b""
                    deadline = time.monotonic() + 6
                    while marker not in seen:
                        assert select.select(
                            [master], [], [], max(0, deadline - time.monotonic())
                        )[0], seen
                        seen += os.read(master, 4096)

                if not failure:
                    expect(b"ready")
                    fcntl.ioctl(
                        slave, termios.TIOCSWINSZ, struct.pack("HHHH", 32, 127, 0, 0)
                    )
                    proc.send_signal(signal.SIGWINCH)
                    expect(b"size 127")
                    os.write(master, b"draft")
                    expect(b"received")
                    proc.send_signal(signal.SIGINT)
                assert proc.wait(timeout=6) == (127 if failure else 23)
                assert b"draft" not in proc.stderr.read()
            finally:
                if proc.poll() is None:
                    proc.kill()
    finally:
        os.close(master)
        os.close(slave)
