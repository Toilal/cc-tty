"""Codex tabs found from their processes, their conversations and their names."""

from __future__ import annotations

import json
import os
import signal
import socket
import struct
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from cc_tty import (
    codex_daemon,
    codex_tabs,
    delegate,
    locks,
    names,
    naming,
    procs,
    registry,
    runs,
    sessions,
)
from cc_tty.cli import main
from cc_tty.commands import auto_name, doctor, exec_run
from cc_tty.commands import close as close_command
from cc_tty.terminals.ghostty import macos
from tests.test_delegate import _write_live_session

NOW = 1_800_000_000


@pytest.fixture
def machine(monkeypatch, isolated_home):
    """The Codex clients a test opens, as the process table shows them."""
    repo = isolated_home / "api"
    (repo / ".git").mkdir(parents=True)
    alive: dict[int, procs.CodexClient] = {}
    env: dict[tuple[int, str], str] = {}

    def client(pid, *args, cwd=repo, started_at=None, marked=False):
        started = NOW + pid if started_at is None else started_at
        alive[pid] = procs.CodexClient(
            pid=pid,
            start=f"start {pid}",
            started_at=started,
            cwd=str(cwd),
            surface=f"0x{pid}",
            terminal="ghostty",
            home=None,
            marked=marked,
            command=procs._codex_command(list(args)),
        )

    is_alive = procs.is_alive
    monkeypatch.setattr(
        procs,
        "is_alive",
        lambda pid, start=None: (
            alive[pid].start == start if pid in alive else is_alive(pid, start)
        ),
    )
    monkeypatch.setattr(procs, "codex_clients", lambda: list(alive.values()))
    monkeypatch.setattr(procs, "environ_var", lambda pid, key: env.get((pid, key)))
    monkeypatch.setattr(codex_tabs, "time", SimpleNamespace(time=lambda: NOW + 1000))
    return SimpleNamespace(client=client, alive=alive, env=env, repo=repo)


class FakeDaemon:
    """A Codex app server, on a real socket."""

    def __init__(self, home: Path) -> None:
        self.home = home
        self.threads: list[dict[str, object]] = []
        self.requests: list[tuple[str, dict[str, object]]] = []
        self.replies: dict[str, object] = {}
        self.results: dict[str, object] = {}
        self.refused: set[str] = set()
        self.cut: set[str] = set()
        self.silent = self.closing = False
        self.folder = tempfile.TemporaryDirectory(prefix="cdx")
        path = Path(self.folder.name) / "s"
        self.listener = socket.socket(socket.AF_UNIX)
        self.listener.bind(str(path))
        self.listener.listen()
        control = home / ".codex" / "app-server-control"
        control.mkdir(parents=True)
        (control / "app-server-control.sock").symlink_to(path)
        self.serving = threading.Thread(target=self._serve, daemon=True)
        self.serving.start()

    def thread(self, cwd: Path, created_at: float = NOW + 11, **fields: object) -> str:
        thread_id = str(uuid4())
        self.threads.append(
            {
                "id": thread_id,
                "cwd": str(cwd),
                "createdAt": int(created_at),
                "source": "vscode",
                "threadSource": "user",
                "name": None,
                **fields,
            }
        )
        return thread_id

    def asked(self, method: str) -> list[dict[str, object]]:
        return [params for name, params in self.requests if name == method]

    def close(self) -> None:
        # A thread left in `accept` could take the next test's connection, once
        # its listener has the same file descriptor.
        self.closing = True
        with socket.socket(socket.AF_UNIX) as last:
            last.connect(self.listener.getsockname())
        self.serving.join()
        self.listener.close()
        self.folder.cleanup()

    def _serve(self) -> None:
        while True:
            connection, _ = self.listener.accept()
            with connection:
                if self.closing:
                    return
                try:
                    self._talk(connection)
                except (OSError, struct.error):
                    continue

    def _talk(self, connection: socket.socket) -> None:
        stream = connection.makefile("rb")
        while stream.readline() not in (b"\r\n", b""):
            pass
        connection.sendall(b"HTTP/1.1 101 Switching Protocols\r\n\r\n")
        while True:
            _, second = struct.unpack("!BB", stream.read(2))
            size = second & 0x7F
            assert second & 0x80, "a client masks its frames"
            if size == 126:
                (size,) = struct.unpack("!H", stream.read(2))
            mask = stream.read(4)
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(stream.read(size)))
            message = json.loads(data)
            if "id" not in message or self.silent:
                continue
            params = message.get("params", {})
            self.requests.append((message["method"], params))
            if message["method"] in self.cut:
                return
            body = {"id": message["id"], **self._answer(message["method"], params)}
            # A notification, a ping, then the answer in two frames.
            self._frame(connection, 0x81, b'{"method":"noise"}')
            self._frame(connection, 0x89, b"")
            assert stream.read(6)[0] == 0x8A
            text = json.dumps(body).encode()
            self._frame(connection, 0x01, text[:5])
            self._frame(connection, 0x80, text[5:])

    def _answer(self, method: str, params: dict[str, object]) -> dict[str, object]:
        if params.get("threadId") in self.refused:
            return {"error": {"message": "no"}}
        if method in self.replies:
            return {"error": self.replies[method]}
        if method in self.results:
            return {"result": self.results[method]}
        if method == "thread/loaded/list":
            return {"result": {"data": [t["id"] for t in self.threads]}}
        if method == "thread/start":
            started = self.thread(Path(str(params["cwd"])))
            return {"result": {"thread": {"id": started}}}
        if method in ("thread/read", "thread/name/set"):
            known = (t for t in self.threads if t["id"] == params["threadId"])
            if (thread := next(known, None)) is None:
                return {"error": {"message": "no thread"}}
            if method == "thread/name/set":
                thread["name"] = params["name"]
                titled(self.home, (str(thread["id"]), str(params["name"])))
                return {"result": {}}
            return {"result": {"thread": thread}}
        return {"result": {}}

    @staticmethod
    def _frame(connection: socket.socket, first: int, data: bytes) -> None:
        size = len(data)
        head = (
            struct.pack("!BB", first, size)
            if size < 126
            else struct.pack("!BBH", first, 126, size)
        )
        connection.sendall(head + data)


@pytest.fixture
def daemon(machine, isolated_home):
    server = FakeDaemon(isolated_home)
    yield server
    server.close()


def shown() -> dict[int, tuple[str, str | None]]:
    return {s.pid: (s.session_id, s.name) for s in sessions.live()}


def titled(home: Path, *entries: tuple[str, str]) -> None:
    index = home / ".codex" / "session_index.jsonl"
    index.parent.mkdir(exist_ok=True)
    with index.open("a") as lines:
        for thread, name in entries:
            lines.write(json.dumps({"id": thread, "thread_name": name}) + "\n")


@pytest.mark.parametrize("args", [[], ["--no-daemon"], ["resume"]])
def test_a_hand_typed_codex_is_listed_and_named(machine, args) -> None:
    machine.client(10, *args)
    [session] = sessions.live()
    assert (session.agent, session.name, session.terminal_id) == (
        "codex",
        "api",
        "0x10",
    )
    assert session.session_id == "codex_tab-10-start10"


def test_codex_takes_the_number_after_claude(machine, isolated_home, capsys) -> None:
    _write_live_session(isolated_home / ".claude", "c", machine.repo, name="api")
    machine.client(10)
    assert main(["ps", "--json"]) == 0
    listed = {e["kind"]: e["name"] for e in json.loads(capsys.readouterr().out)}
    assert listed == {"claude": "api", "codex": "api2"}


def test_claude_takes_the_number_after_codex(machine, monkeypatch) -> None:
    machine.client(10)
    monkeypatch.setattr(procs, "find_claude_pid", os.getpid)
    assert auto_name.suggested_name(str(machine.repo)) == "api2"
    # Its `/rename` has yet to run: the name is held for it meanwhile.
    machine.client(11)
    assert {name for _, name in shown().values()} == {"api", "api3"}
    assert delegate.session_name_for(machine.repo) == "api4"
    assert auto_name.suggested_name(str(machine.repo)) == "api2"


def test_a_name_held_for_a_claude_that_never_took_it_expires(
    machine, monkeypatch
) -> None:
    names.reserve("claude", os.getpid(), "api")
    assert "api" in names.taken([])
    later = time.time() + names.RENAME_SECONDS + 1
    monkeypatch.setattr(names, "time", SimpleNamespace(time=lambda: later))
    assert "api" not in names.taken([])


@pytest.fixture
def real_locks(monkeypatch) -> None:
    """Locks waited for, not given up at once by a clock that skips the wait."""
    monkeypatch.setattr(locks, "time", time)


def test_a_codex_starting_as_claude_is_named_gets_another_name(
    machine, monkeypatch, real_locks
) -> None:
    monkeypatch.setattr(procs, "find_claude_pid", os.getpid)
    unique, other = names.unique, threading.Thread(target=shown)

    def meanwhile(base, taken):
        if other.ident is None:
            machine.client(10)
            other.start()
            other.join(0.3)
        return unique(base, taken)

    monkeypatch.setattr(names, "unique", meanwhile)
    assert auto_name.suggested_name(str(machine.repo)) == "api"
    other.join()
    assert shown()[10][1] == "api2"


@pytest.mark.parametrize("opened", [True, False])
def test_a_codex_waits_for_the_name_being_given(machine, real_locks, opened) -> None:
    machine.client(10)
    found: list[dict[int, tuple[str, str | None]]] = []
    listing = threading.Thread(target=lambda: found.append(shown()))
    with names.allocation_lock():
        listing.start()
        listing.join(0.3)
        if opened:
            runs.create("claude", machine.repo, "claude", "api")
        else:
            entry = {"agent": "codex", "pid": 10, "start": "start 10"}
            names.record([{**entry, "name": "api7", "at": NOW}])
    listing.join()
    assert found[0][10][1] == ("api2" if opened else "api7")


def test_names_follow_the_order_of_start_and_never_change(machine) -> None:
    machine.client(12)
    machine.client(11)
    machine.client(10)
    assert [shown()[pid][1] for pid in (10, 11, 12)] == ["api", "api2", "api3"]
    del machine.alive[10]
    assert {pid: name for pid, (_, name) in shown().items()} == {
        11: "api2",
        12: "api3",
    }
    machine.client(13)
    assert shown()[13][1] == "api"


def test_the_names_are_written_only_when_they_change(machine, monkeypatch) -> None:
    machine.client(10)
    first = shown()
    written = []
    monkeypatch.setattr(names, "record", written.append)
    machine.client(10, started_at=NOW + 10.004)
    assert shown() == first
    assert not written


def test_a_reused_pid_keeps_no_name(machine) -> None:
    machine.client(10)
    machine.client(11)
    assert shown()[11][1] == "api2"
    del machine.alive[10], machine.alive[11]
    machine.client(11)
    machine.alive[11] = procs.CodexClient(
        **{**machine.alive[11].__dict__, "start": "another"}
    )
    assert shown()[11][1] == "api"


def test_a_tab_opened_by_cc_tty_keeps_its_name(machine) -> None:
    tab = runs.create("codex", machine.repo, "codex", "web > api")
    tab.pid, tab.proc_start = os.getpid(), procs.proc_start(os.getpid())
    tab.save()
    machine.client(10)
    machine.env[10, runs.RUN_ID_ENV] = tab.run_id
    machine.client(11)
    assert [shown()[pid][1] for pid in (10, 11)] == ["web > api", "api"]


def test_the_conversation_of_the_only_client_is_known_and_named(
    machine, daemon
) -> None:
    machine.client(10)
    thread = daemon.thread(machine.repo)
    assert shown() == {10: ("codex_" + thread, "api")}
    assert daemon.threads[0]["name"] == "api"
    count = len(daemon.requests)
    assert shown() == {10: ("codex_" + thread, "api")}
    assert len(daemon.requests) == count


@pytest.mark.parametrize(
    ("config", "args", "named"),
    [
        ("config.toml", [], False),
        ("work.config.toml", [], True),
        ("work.config.toml", ["-p", "work"], False),
        ("work.config.toml", ["-pwork"], False),
        ("work.config.toml", ["-p=work"], False),
        ("work.config.toml", ["--profile=work"], False),
        ("other.toml", ["-c", 'tui.terminal_title=["project"]'], False),
        ("other.toml", ['-ctui.terminal_title=["project"]'], False),
        ("other.toml", ['--config=tui.terminal_title = ["project"]'], False),
        ("other.toml", ["-c", "model=x"], True),
        ("config.toml", ["-c", 'tui.terminal_title=["thread-name"]'], True),
    ],
)
def test_a_title_that_hides_the_name_leaves_the_conversation_to_codex(
    machine, daemon, isolated_home, config, args, named
) -> None:
    (isolated_home / ".codex" / config).write_text(
        '[tui]\nterminal_title = ["spinner", "project"]\n'
    )
    machine.client(10, "--remote", "unix://", *args)
    thread = daemon.thread(machine.repo)
    assert shown() == {10: ("codex_" + thread, "api")}
    assert bool(daemon.asked("thread/name/set")) is named


@pytest.mark.parametrize("conversations", [1, 2])
def test_two_clients_of_one_directory_are_never_told_apart(
    machine, daemon, conversations
) -> None:
    machine.client(10)
    machine.client(11)
    for _ in range(conversations):
        daemon.thread(machine.repo)
    assert shown() == {
        10: ("codex_tab-10-start10", "api"),
        11: ("codex_tab-11-start11", "api2"),
    }
    assert not daemon.asked("thread/name/set")


def test_the_conversation_of_a_closed_tab_is_not_the_other_ones(
    machine, daemon
) -> None:
    machine.client(10)
    machine.client(11)
    daemon.thread(machine.repo, created_at=NOW + 12)
    shown()
    del machine.alive[10]
    assert shown() == {11: ("codex_tab-11-start11", "api2")}
    assert daemon.threads[0]["name"] is None


@pytest.mark.parametrize(
    "case",
    ["two", "older", "elsewhere", "exec", "subagent", "temporary", "picker", "owned"],
)
def test_a_doubtful_conversation_is_not_tied(machine, daemon, case) -> None:
    machine.client(10, *(["resume"] if case == "picker" else []))
    fields = {
        "exec": {"source": "exec"},
        "subagent": {"threadSource": "subagent"},
        "temporary": {"ephemeral": True},
        "older": {"created_at": NOW},
    }.get(case, {})
    cwd = machine.repo.parent if case == "elsewhere" else machine.repo
    thread = daemon.thread(cwd, **fields)
    if case == "two":
        daemon.thread(cwd)
    if case == "owned":
        tab = runs.create("codex", machine.repo, "codex", "mine")
        tab.session_id = "codex_" + thread
        tab.save()
    assert shown()[10] == ("codex_tab-10-start10", "api")


def test_a_marked_client_tells_its_conversation_itself(machine, daemon) -> None:
    machine.client(10, "--remote", "unix://", marked=True)
    daemon.thread(machine.repo)
    assert shown()[10] == ("codex_tab-10-start10", "api")


def test_the_conversation_named_on_the_command_line(machine, daemon) -> None:
    thread = daemon.thread(machine.repo, created_at=NOW - 5000)
    machine.client(10, "resume", thread)
    assert shown() == {10: ("codex_" + thread, "api")}
    assert daemon.threads[0]["name"] == "api"
    machine.client(11, "resume", thread)
    assert [key for key, _ in shown().values()] == [
        "codex_tab-10-start10",
        "codex_tab-11-start11",
    ]


def test_a_name_the_user_chose_is_kept_and_counted(
    machine, daemon, isolated_home
) -> None:
    thread = daemon.thread(machine.repo, created_at=NOW - 5000, name="release")
    titled(isolated_home, (thread, "release"))
    machine.client(10, "resume", thread)
    assert shown()[10][1] == "release"
    assert not daemon.asked("thread/name/set")
    fresh = daemon.thread(machine.repo, created_at=NOW + 12)
    machine.client(11)
    assert shown()[11] == ("codex_" + fresh, "api")
    titled(isolated_home, (fresh, "api"), (fresh, "review"))
    assert shown()[11][1] == "review"
    machine.client(12)
    assert [shown()[pid][1] for pid in (10, 11, 12)] == ["release", "review", "api"]


@pytest.mark.parametrize(
    ("had", "name"),
    [("api", "api2"), ("web > api", "web > api"), ("api7", "api7"), ("api1", "api1")],
)
def test_a_resumed_conversation_never_takes_a_running_tabs_name(
    machine, daemon, isolated_home, had, name
) -> None:
    machine.client(10)
    assert shown()[10][1] == "api"
    old = daemon.thread(machine.repo, created_at=NOW - 5000, name=had)
    titled(isolated_home, (old, had))
    machine.client(11, "resume", old)
    for _ in range(2):
        assert shown() == {
            10: ("codex_tab-10-start10", "api"),
            11: ("codex_" + old, name),
        }
    renamed = [{"threadId": old, "name": name}] if name != had else []
    assert daemon.asked("thread/name/set") == renamed


def test_a_handed_over_name_is_numbered_when_resumed(
    machine, daemon, isolated_home
) -> None:
    threads = [daemon.thread(machine.repo, NOW - 5000) for _ in range(2)]
    titled(isolated_home, *((thread, "web > api") for thread in threads))
    machine.client(10, "resume", threads[0])
    machine.client(11, "resume", threads[1])
    assert [shown()[pid][1] for pid in (10, 11)] == ["web > api", "web > api2"]


def test_the_users_name_wins_over_one_cc_tty_gave(
    machine, daemon, isolated_home
) -> None:
    old = daemon.thread(machine.repo, created_at=NOW - 5000, name="api")
    titled(isolated_home, (old, "api"))
    machine.client(10, "resume", old)
    assert shown()[10][1] == "api"
    machine.client(11)
    assert shown()[11][1] == "api2"
    titled(isolated_home, (old, "api2"))
    assert shown()[10][1] == "api2"
    assert not daemon.asked("thread/name/set")


@pytest.mark.parametrize("looks", [[["review"], ["api"]], [["review", "api"]]])
def test_a_name_chosen_again_is_no_longer_cc_ttys(
    machine, daemon, isolated_home, looks
) -> None:
    thread = daemon.thread(machine.repo)
    machine.client(10)
    assert shown()[10][1] == "api"
    for chosen in looks:
        titled(isolated_home, *((thread, name) for name in chosen))
        for _ in range(2):
            assert shown()[10][1] == chosen[-1]
    assert daemon.asked("thread/name/set") == [{"threadId": thread, "name": "api"}]
    [entry] = names.given()
    assert "ours" not in entry


def test_the_first_name_a_user_gives_counts_as_taken(
    machine, daemon, isolated_home
) -> None:
    web = isolated_home / "web"
    web.mkdir()
    (isolated_home / ".codex" / "config.toml").write_text("[tui]\nterminal_title = []")
    thread = daemon.thread(machine.repo)
    machine.client(10)
    shown()
    titled(isolated_home, (thread, "web"))
    machine.client(11, cwd=web)
    assert [shown()[pid][1] for pid in (10, 11)] == ["api", "web2"]
    assert delegate.session_name_for(web) == "web3"
    titled(isolated_home, (thread, "docs"))
    assert shown()[10][1] == "docs"
    assert delegate.session_name_for(web) == "web"


def test_a_title_codex_gave_by_itself_renames_nothing(
    machine, daemon, isolated_home
) -> None:
    thread = daemon.thread(machine.repo, name="Fix the login")
    titled(isolated_home, (thread, "Fix the login"))
    machine.client(10)
    assert shown() == {10: ("codex_" + thread, "api")}
    assert not daemon.asked("thread/name/set")


@pytest.mark.parametrize("fault", ["silent", "refuses", "absent", "stranger"])
def test_a_daemon_that_does_not_answer_costs_no_tab(
    machine, daemon, monkeypatch, isolated_home, fault
) -> None:
    monkeypatch.setattr(codex_tabs, "DAEMON_SECONDS", 0.2)
    machine.client(10)
    daemon.thread(machine.repo)
    daemon.silent = fault == "silent"
    if fault == "refuses":
        daemon.replies["thread/read"] = {"message": "no"}
    if fault == "absent":
        control = isolated_home / ".codex" / "app-server-control"
        (control / "app-server-control.sock").unlink()
    if fault == "stranger":
        monkeypatch.setattr(codex_daemon.os, "getuid", lambda: -1)
    assert shown() == {10: ("codex_tab-10-start10", "api")}
    started = time.monotonic()
    assert shown() == {10: ("codex_tab-10-start10", "api")}
    assert time.monotonic() - started < 0.2


def test_a_name_refused_by_the_daemon_is_tried_again(
    machine, daemon, monkeypatch
) -> None:
    machine.client(10)
    daemon.thread(machine.repo)
    daemon.replies["thread/name/set"] = {"message": "no"}
    assert shown()[10][1] == "api"
    del daemon.replies["thread/name/set"]
    shown()
    assert daemon.threads[0]["name"] is None
    later = NOW + 1000 + codex_tabs.ASK_SECONDS
    monkeypatch.setattr(codex_tabs, "time", SimpleNamespace(time=lambda: later))
    shown()
    assert daemon.threads[0]["name"] == "api"


def test_a_conversation_the_daemon_refuses_holds_up_no_other(
    machine, daemon, isolated_home
) -> None:
    web = isolated_home / "web"
    web.mkdir()
    daemon.refused.add(daemon.thread(isolated_home))
    thread = daemon.thread(machine.repo)
    machine.client(10)
    assert shown()[10][0] == "codex_" + thread
    gone, kept = (daemon.thread(web, created_at=NOW - 5000) for _ in range(2))
    daemon.refused.add(gone)
    machine.client(11, "resume", gone, cwd=web)
    machine.client(12, "resume", kept, cwd=web)
    assert [shown()[pid][1] for pid in (11, 12)] == ["web", "web2"]
    assert {t["id"]: t["name"] for t in daemon.threads[2:]} == {
        gone: None,
        kept: "web2",
    }


def test_an_unwritable_list_of_names_still_names(machine, monkeypatch) -> None:
    def full(*args: object, **kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(names, "record", full)
    machine.client(10)
    machine.client(11)
    assert [name for _, name in shown().values()] == ["api", "api2"]


def test_a_large_request_and_answer(daemon, isolated_home) -> None:
    with codex_daemon.Daemon(isolated_home / ".codex", 5) as server:
        server.request("noop", text="x" * 300)
        for _ in range(20):
            daemon.thread(isolated_home)
        assert len(server.request("thread/loaded/list")["data"]) == 20
        daemon.replies["noop"] = {"message": "no"}
        with pytest.raises(codex_daemon.Unavailable):
            server.request("noop")


@pytest.mark.spawns
def test_a_shared_conversation_is_created_and_named(
    daemon, isolated_home, monkeypatch
) -> None:
    program = isolated_home / "codex"
    program.write_text(f'#!/bin/sh\necho "$@" >> "{isolated_home}/ran"\n')
    program.chmod(0o755)
    env = {"HOME": str(isolated_home), "PATH": os.environ["PATH"]}
    thread = naming.create_shared([str(program)], env, "/src/api", "api2")
    assert (isolated_home / "ran").read_text() == "app-server daemon start\n"
    assert daemon.threads[0]["id"] == thread
    assert daemon.threads[0]["name"] == "api2"
    daemon.replies["thread/name/set"] = {"message": "no"}
    with pytest.raises(OSError, match="resume") as error:
        naming.create_shared([str(program)], env, "/src/api", "api3")
    assert "--no-daemon" not in str(error.value)


@pytest.mark.spawns
@pytest.mark.parametrize("local", [False, True])
def test_the_shell_function_keeps_the_mode_typed(
    machine, daemon, isolated_home, monkeypatch, local
) -> None:
    program = isolated_home / "codex"
    program.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > ran\n')
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{isolated_home}:{os.environ['PATH']}")
    monkeypatch.setattr(exec_run.signal, "signal", lambda *args: None)
    monkeypatch.setattr(exec_run.naming, "create", lambda *args: str(uuid4()))
    monkeypatch.chdir(machine.repo)
    machine.client(10)
    assert shown()[10][1] == "api"
    line = ["codex-shell", "--launch", *(["--no-daemon"] if local else [])]
    assert main(line) == 0
    ran = (machine.repo / "ran").read_text().splitlines()
    assert ran[0] == ("--no-daemon" if local else "--remote")
    assert ran[-4:-2] == ["-c", naming.TITLE]
    assert ran[-2] == "resume"
    [tab] = runs.all_records()
    assert (tab.name, tab.session_id) == ("api2", "codex_" + ran[-1])
    if not local:
        assert ran[1] == "unix://"
        assert daemon.threads[0]["id"] == ran[-1]
        assert daemon.threads[0]["name"] == "api2"


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ([], procs.CodexCommand()),
        (["--no-daemon"], procs.CodexCommand(local=True)),
        (["-C", "/src", "fix it"], procs.CodexCommand(directory="/src")),
        (["--cd=/src"], procs.CodexCommand(directory="/src")),
        (["-C/src"], procs.CodexCommand(directory="/src")),
        (["--remote", "unix://"], procs.CodexCommand(remote="unix://")),
        (
            ["-c", "a=1", "resume", "-m", "x", "abc", "go on"],
            procs.CodexCommand(conversation="resume", target="abc", configured=True),
        ),
        (["--profile=x"], procs.CodexCommand(profile="x", configured=True)),
        (["--oss"], procs.CodexCommand(configured=True)),
        (["-m", "x", "--search"], procs.CodexCommand()),
        (["fork"], procs.CodexCommand(conversation="fork")),
        (["-i", "a.png", "b.png", "-C", "/s"], procs.CodexCommand(directory="/s")),
        (["--", "exec"], procs.CodexCommand()),
        (["exec", "x"], None),
        (["-m", "x", "exec"], None),
        (["app-server", "--listen", "unix://"], None),
        (["doctor"], None),
    ],
)
def test_codex_command_lines(args, expected) -> None:
    assert procs._codex_command(args) == expected


REAL_CLIENTS = procs.codex_clients


def test_clients_from_the_process_table(monkeypatch) -> None:
    ghostty = {"TERM_PROGRAM": "ghostty", "GHOSTTY_SURFACE_ID": "0x1"}
    table = {
        1: ([], "/dev/pts/1", ghostty),
        2: (["-C", "../web"], "/dev/pts/2", {**ghostty, "CC_TTY_CLIENT": "t"}),
        3: (["exec", "x"], "/dev/pts/3", ghostty),
        4: (["app-server"], None, ghostty),
        5: ([], None, ghostty),
        6: ([], "/dev/pts/6", {**ghostty, "TERM_PROGRAM": "tmux"}),
        7: ([], "/dev/pts/7", {}),
    }
    monkeypatch.setattr(procs, "_own_pids", lambda comm: list(table))
    monkeypatch.setattr(
        procs, "info", lambda pid: procs.ProcInfo(9, "codex", "s", started_at=9 - pid)
    )
    monkeypatch.setattr(procs, "_codex_args", lambda pid: table[pid][0])
    monkeypatch.setattr(procs, "tty_of", lambda pid: table[pid][1])
    monkeypatch.setattr(procs, "environ_var", lambda pid, key: table[pid][2].get(key))
    monkeypatch.setattr(procs, "cwd_of", lambda pid: "/src/api")
    found = [(c.pid, c.cwd, c.marked) for c in REAL_CLIENTS()]
    assert found == [(2, "/src/web", True), (1, "/src/api", False)]


@pytest.mark.skipif(not procs.LINUX, reason="reads /proc")
def test_the_start_and_directory_of_a_process() -> None:
    process = procs.info(os.getpid())
    assert process
    assert abs(procs._started_at(process) - time.time()) < 86400
    assert procs._started_at(process) <= time.time()
    assert procs.cwd_of(os.getpid()) == os.getcwd()


@pytest.mark.skipif(procs.LINUX, reason="asks libproc")
def test_the_directory_of_a_process_on_macos() -> None:
    assert procs.cwd_of(os.getpid()) == os.getcwd()


@pytest.mark.parametrize(
    ("config", "loaded", "status"),
    [
        (None, False, doctor.OK),
        ('terminal_title = ["spinner", "project"]', False, doctor.WARN),
        ('terminal_title = ["spinner", "project"]', True, None),
        ('terminal_title = ["thread-name"]', False, doctor.OK),
        ('terminal_title = ["thread"]', False, doctor.OK),
        ("terminal_title = []", False, doctor.WARN),
    ],
)
def test_doctor_tells_when_the_title_hides_the_name(
    monkeypatch, isolated_home, config, loaded, status
) -> None:
    monkeypatch.setattr(doctor.shutil, "which", lambda name: "/usr/bin/codex")
    if loaded:
        monkeypatch.setenv("CC_TTY_CODEX_SHELL", "1")
    if config:
        (isolated_home / ".codex").mkdir()
        (isolated_home / ".codex" / "config.toml").write_text(f"[tui]\n{config}\n")
    checks = doctor._codex_naming()
    assert [check.status for check in checks] == ([status] if status else [])
    if status == doctor.WARN:
        assert "thread-name" in checks[0].detail
        assert "codex-shell" in checks[0].detail


def test_no_state_is_written_without_a_codex_tab(machine) -> None:
    assert sessions.live() == []
    assert not (registry.state_dir() / "names.json").exists()


@pytest.fixture
def closed(monkeypatch) -> list[int]:
    """The processes whose tab was closed."""
    pids: list[int] = []

    def close(session, before):
        before()
        pids.append(session.pid)
        return True

    monkeypatch.setattr(
        close_command.terminals, "backend", lambda: SimpleNamespace(close=close)
    )
    return pids


@pytest.mark.parametrize("caller", ["itself", "unknown", "other", "shell"])
def test_a_shared_codex_never_closes_its_own_tab(
    machine, daemon, monkeypatch, closed, capsys, caller
) -> None:
    machine.client(10)
    if caller == "unknown":
        machine.client(11)
        thread = daemon.thread(machine.repo)
    else:
        thread = daemon.thread(machine.repo)
        shown()
        other = daemon.thread(machine.repo, created_at=NOW + 20)
        machine.client(11)
        thread = other if caller == "other" else thread
    if caller != "shell":
        monkeypatch.setenv("CODEX_THREAD_ID", thread)
    allowed = caller in ("other", "shell")
    assert main(["close", "api"]) == (0 if allowed else 1)
    assert closed == ([10] if allowed else [])
    assert ("refusing to close" in capsys.readouterr().err) is not allowed


def test_an_unknown_codex_still_closes_a_known_session(
    machine, daemon, monkeypatch, closed, isolated_home
) -> None:
    _write_live_session(isolated_home / ".claude", "c", machine.repo, name="mine")
    machine.client(10)
    monkeypatch.setenv("CODEX_THREAD_ID", str(uuid4()))
    assert main(["close", "mine"]) == 0
    assert closed == [os.getpid()]


@pytest.mark.parametrize("known", [False, True])
@pytest.mark.parametrize("gone", [False, True])
def test_a_tab_found_from_its_process_is_focused_on_macos(
    machine, daemon, monkeypatch, known, gone
) -> None:
    machine.client(10)
    if known:
        daemon.thread(machine.repo)
    calls = []

    def script(body, *args):
        if body == macos.LIST_TERMINAL_TTYS:
            if gone:
                machine.alive.clear()
            return "1\t/dev/ttys001\n2\t/dev/ttys002"
        calls.append(args)
        return "ok"

    monkeypatch.setattr(macos, "osascript", script)
    monkeypatch.setattr(procs, "tty_of", lambda pid: "/dev/ttys002")
    [session] = sessions.live()
    assert session.session_id.startswith("codex_tab-") is not known
    assert macos.MacOSBackend().focus(session) is not gone
    assert calls == ([] if gone else [("focus", "2")])


@pytest.mark.parametrize("known", [False, True])
@pytest.mark.parametrize("gone", [False, True])
def test_a_tab_found_from_its_process_is_stopped_in_place(
    machine, daemon, monkeypatch, capsys, known, gone
) -> None:
    machine.client(10)
    if known:
        daemon.thread(machine.repo)
    [session] = sessions.live()
    if gone:
        machine.alive.clear()
    signalled = []
    monkeypatch.setattr(close_command, "one_session", lambda query: session)
    monkeypatch.setattr(close_command.os, "kill", lambda *args: signalled.append(args))
    assert main(["close", "--keep-shell", "api"]) == int(gone)
    assert signalled == ([] if gone else [(10, signal.SIGTERM)])
    assert ("no longer running" in capsys.readouterr().err) is gone
