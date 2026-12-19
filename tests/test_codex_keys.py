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
restored=termios.tcgetattr(0)
# Compare the editing flags changed by raw mode. Darwin tracks additional
# transient flags while switching line disciplines.
mask=termios.ICANON|termios.ISIG|termios.ECHO|termios.IEXTEN
assert attrs[3]&mask==restored[3]&mask
assert attrs[0:2]==restored[0:2] and attrs[6]==restored[6],(attrs,restored)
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
                assert proc.wait(timeout=6) == (127 if failure else 23), (
                    proc.stderr.read()
                )
                assert b"draft" not in proc.stderr.read()
            finally:
                if proc.poll() is None:
                    proc.kill()
    finally:
        os.close(master)
        os.close(slave)


@pytest.mark.spawns
def test_suspend():
    master, slave = os.openpty()
    client = "import os,signal;os.kill(os.getpid(),signal.SIGSTOP);exit(14)"
    try:
        before = termios.tcgetattr(slave)
        with subprocess.Popen(
            [sys.executable, "-c", PROBE, sys.executable, "-c", client],
            stdin=slave,
            stdout=slave,
            stderr=subprocess.PIPE,
            env={**os.environ, "PYTHONPATH": str(Path(keys.__file__).parents[1])},
        ) as proc:
            try:
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    pid, status = os.waitpid(proc.pid, os.WNOHANG | os.WUNTRACED)
                    if pid:
                        assert os.WIFSTOPPED(status)
                        break
                    time.sleep(0.02)
                else:
                    pytest.fail("relay never stopped")
                assert (
                    termios.tcgetattr(slave)[3] & termios.ICANON
                    == before[3] & termios.ICANON
                )
                proc.send_signal(signal.SIGCONT)
                assert proc.wait(timeout=5) == 14, proc.stderr.read()
            finally:
                if proc.poll() is None:
                    proc.kill()
    finally:
        os.close(master)
        os.close(slave)


@pytest.mark.parametrize("redirected", [0, 1])
def test_redirected(monkeypatch, redirected, capsys):
    from cc_tty import agents
    from cc_tty.cli import main

    monkeypatch.setattr(os, "isatty", lambda fd: fd != redirected)
    monkeypatch.setattr(procs, "tty_of", lambda pid: "/dev/fake")
    monkeypatch.setattr(procs, "proc_start", lambda pid: "start")
    monkeypatch.setenv("TERM_PROGRAM", "ghostty")
    monkeypatch.setenv("GHOSTTY_SURFACE_ID", "abc")
    monkeypatch.setattr(agents, "executable", lambda _: pytest.fail("tried to launch"))
    assert main(["codex", "--keys"]) == 1
    assert "stdin and stdout" in capsys.readouterr().err


def test_delayed_fragment(monkeypatch):
    calls = []
    parser = keys.Input(lambda key: calls.append(key) is None)
    monkeypatch.setattr(keys, "time", SimpleNamespace(monotonic=lambda: 1.0))
    assert parser.feed(b"\x1b[") == b""
    monkeypatch.setattr(keys.time, "monotonic", lambda: 1.15)
    assert parser.expire() == b""
    assert parser.feed(b"1;5C") == b""
    assert calls == ["C"]
    assert parser.feed(b"\x1b") == b""
    monkeypatch.setattr(keys.time, "monotonic", lambda: 2.0)
    assert parser.expire() == b"\x1b"


def test_restart_escape(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(keys, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    parser = keys.Input(lambda _: True)
    assert parser.feed(b"\x1b[\x1b") == b"\x1b["
    clock[0] = 0.15
    assert parser.expire() == b"\x1b"


@pytest.mark.parametrize("flag", ["--no-daemon", "--remote=unix://other"])
def test_keys_bypass(monkeypatch, flag):
    from cc_tty import agents
    from cc_tty.cli import main

    monkeypatch.setattr(os, "isatty", lambda fd: False)
    monkeypatch.setattr(procs, "tty_of", lambda pid: "/dev/fake")
    monkeypatch.setattr(procs, "proc_start", lambda pid: "start")
    monkeypatch.setenv("TERM_PROGRAM", "ghostty")
    monkeypatch.setenv("GHOSTTY_SURFACE_ID", "abc")
    monkeypatch.setattr(agents, "executable", lambda _: "codex")

    def execv(exe, args):
        assert args == ["codex", flag]
        raise SystemExit

    monkeypatch.setattr(os, "execv", execv)
    with pytest.raises(SystemExit):
        main(["codex", "--keys", flag])
