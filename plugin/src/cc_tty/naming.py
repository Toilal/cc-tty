"""Name a fresh thread before letting its interactive client take the terminal."""

from __future__ import annotations

import json
import os
import selectors
import shlex
import signal
import subprocess
import time
from contextlib import suppress
from pathlib import Path
from typing import Any
from uuid import UUID

from cc_tty import codex_daemon

TIMEOUT = 15.0
TITLE = 'tui.terminal_title=["spinner","thread-name"]'
# Without `--remote`, a client given its own configuration runs a server of its own,
# which refuses a conversation the daemon holds.
ATTACHED = ("--remote", "unix://", "-c", TITLE)


class Server:
    def __init__(self, process: subprocess.Popen[bytes]):
        self.process = process
        self.deadline = time.monotonic() + TIMEOUT
        self.buffer = b""

    def request(self, number: int | None, method: str, **params: Any) -> Any:
        request: dict[str, Any] = {"method": method, "params": params}
        if number is not None:
            request["id"] = number
        writer, reader = self.process.stdin, self.process.stdout
        assert writer
        assert reader
        with selectors.DefaultSelector() as selector:
            selector.register(writer, selectors.EVENT_WRITE)
            data = (json.dumps(request) + "\n").encode()
            os.set_blocking(writer.fileno(), False)
            while data:
                if not selector.select(self.deadline - time.monotonic()):
                    raise TimeoutError
                data = data[os.write(writer.fileno(), data) :]
            if number is None:
                return None
            selector.unregister(writer)
            selector.register(reader, selectors.EVENT_READ)
            while time.monotonic() < self.deadline:
                while b"\n" not in self.buffer:
                    if time.monotonic() >= self.deadline or not selector.select(
                        self.deadline - time.monotonic()
                    ):
                        raise TimeoutError
                    chunk = os.read(reader.fileno(), 65536)
                    if not chunk or len(self.buffer) > 4_000_000:
                        raise ValueError
                    self.buffer += chunk
                line, self.buffer = self.buffer.split(b"\n", 1)
                response = json.loads(line)
                if isinstance(response, dict) and response.get("id") == number:
                    if "error" in response or not isinstance(
                        response.get("result"), dict
                    ):
                        raise ValueError
                    return response["result"]
            raise TimeoutError


def recovery(
    command: list[str], env: dict[str, str], thread: str | None, shared: bool = False
) -> str:
    """The terminal may inherit neither the original PATH nor CODEX_HOME."""
    argv = ["env"]
    if env.get("CODEX_HOME"):
        argv.append("CODEX_HOME=" + env["CODEX_HOME"])
    argv.extend(command)
    if not shared:
        argv.append("--no-daemon")
    if thread:
        argv.extend(["resume", thread])
    return shlex.join(argv)


def create(command: list[str], env: dict[str, str], cwd: str, name: str) -> str:
    """Never retry a request that may already have created a thread."""
    thread = None
    try:
        with subprocess.Popen(
            [*command, "app-server", "--listen", "stdio://"],
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        ) as process:
            try:
                rpc = Server(process)
                rpc.request(
                    1, "initialize", clientInfo={"name": "cc-tty", "version": "1"}
                )
                rpc.request(None, "initialized")
                result = rpc.request(2, "thread/start", cwd=cwd)
                thread = _thread_id(result)
                rpc.request(3, "thread/name/set", threadId=thread, name=name)
                return thread
            finally:
                # The npm entry point can have a native child holding the pipes.
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
    except (OSError, ValueError, TypeError, KeyError, RecursionError) as error:
        raise _failure(error, recovery(command, env, thread)) from None


def daemon_start(command: list[str]) -> list[str]:
    return [*command, "app-server", "daemon", "start"]


def start_daemon(command: list[str], env: dict[str, str]) -> None:
    """Start the shared daemon when it does not run: a client told to attach to it
    with `--remote` does not."""
    subprocess.run(
        daemon_start(command),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=TIMEOUT,
        check=True,
    )


def create_shared(command: list[str], env: dict[str, str], cwd: str, name: str) -> str:
    """The same on the shared daemon."""
    thread = None
    try:
        start_daemon(command, env)
        home = Path(env.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
        with codex_daemon.Daemon(home, TIMEOUT) as daemon:
            thread = _thread_id(daemon.request("thread/start", cwd=cwd))
            daemon.request("thread/name/set", threadId=thread, name=name)
        return thread
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as e:
        raise _failure(e, recovery(command, env, thread, shared=True)) from None


def _thread_id(result: dict[str, Any]) -> str:
    return str(UUID(str(result["thread"]["id"])))


def _failure(error: Exception, line: str) -> OSError:
    late = isinstance(error, (TimeoutError, subprocess.TimeoutExpired))
    reason = "timed out" if late else "failed"
    return OSError(f"Codex naming {reason}. Run manually in this directory: {line}")
