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
from typing import Any
from uuid import UUID

TIMEOUT = 15.0
TITLE = 'tui.terminal_title=["spinner","thread-name"]'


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


def recovery(command: list[str], env: dict[str, str], thread: str | None) -> str:
    """The terminal may inherit neither the original PATH nor CODEX_HOME."""
    argv = ["env"]
    if env.get("CODEX_HOME"):
        argv.append("CODEX_HOME=" + env["CODEX_HOME"])
    argv.extend(command)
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
                thread = str(UUID(str(result["thread"]["id"])))
                rpc.request(3, "thread/name/set", threadId=thread, name=name)
                return thread
            finally:
                # The npm entry point can have a native child holding the pipes.
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
    except (OSError, ValueError, TypeError, KeyError, RecursionError) as error:
        reason = "timed out" if isinstance(error, TimeoutError) else "failed"
        line = recovery(command, env, thread)
        raise OSError(
            f"Codex naming {reason}. Run manually in this directory: {line}"
        ) from None
