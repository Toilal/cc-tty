"""A real Ghostty for integration tests, isolated from the user's desktop.

Linux: an Xvfb display, Ghostty in software rendering, and the session D-Bus of the
test run, which must be a private one, in a runtime directory of its own: run the
tests under `XDG_RUNTIME_DIR="$(mktemp -d)" dbus-run-session`.
macOS: the Ghostty app of the machine, driven through AppleScript (CI runners only).

Each test gets a Ghostty of its own, started for it and gone with it, and its own
home and state directory: none sees the tabs or the records of another, in whatever
order they run (`CC_TTY_IT_REVERSE=1` runs them last to first).

Sessions are played by `fake_claude.py`, found first on PATH as `claude`.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

import pytest

HERE = Path(__file__).parent
ROOT = HERE.parent.parent
PLUGIN = ROOT / "plugin"
LINUX = sys.platform.startswith("linux")
MACOS = sys.platform == "darwin"
ARTIFACTS = Path(os.environ.get("CC_TTY_IT_ARTIFACTS", ROOT / "integration-artifacts"))


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    if os.environ.get("CC_TTY_IT_REVERSE"):
        items.reverse()


def wait_for(
    predicate: Callable[[], Any], timeout: float = 20, message: str = "condition"
) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.25)
    raise AssertionError(f"timed out after {timeout}s waiting for {message}")


@dataclass
class Ghostty:
    """The running Ghostty, and the environment cc-tty and the sessions share."""

    home: Path
    out: Path
    env: dict[str, str]
    pid: int | None = None
    colors: dict[str, str] = field(default_factory=dict)
    restart: Callable[[], int | None] | None = None

    def crash(self) -> None:
        """Kill Ghostty as a crash would, its tabs going down with it, and start it
        again."""
        assert self.restart is not None
        self.pid = self.restart()

    def cli(
        self,
        *args: str,
        check: bool = True,
        env: dict[str, str] | None = None,
        stdin: str = "",
    ) -> subprocess.CompletedProcess[str]:
        done = subprocess.run(
            [sys.executable, "-m", "cc_tty", *args],
            env={**self.env, **(env or {})},
            input=stdin,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if check and done.returncode != 0:
            raise AssertionError(
                f"cc-tty {' '.join(args)} failed ({done.returncode}):\n"
                f"{done.stdout}\n{done.stderr}"
            )
        return done

    def paint(self, name: str, color: str) -> None:
        """The background color the session named `name` will paint."""
        self.colors[name] = color
        (self.out / "colors.json").write_text(json.dumps(self.colors))

    def started(self, name: str, timeout: float = 20) -> dict[str, Any]:
        record = self.out / "started" / f"{name}.json"
        wait_for(record.exists, timeout, f"session '{name}' to start")
        return dict(json.loads(record.read_text()))

    def started_names(self) -> set[str]:
        return {p.stem for p in (self.out / "started").glob("*.json")}

    def repo(self, name: str) -> Path:
        path = self.home / "src" / name
        (path / ".git").mkdir(parents=True, exist_ok=True)
        return path

    def _python(self, code: str) -> Any:
        """What `code` prints as JSON, run where cc-tty runs."""
        done = subprocess.run(
            [sys.executable, "-c", f"import json; {code}"],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        return json.loads(done.stdout)

    def windows(self) -> list[dict[str, Any]]:
        """Each window's title and tab titles, through AT-SPI (Linux)."""
        return list(
            self._python(
                "from cc_tty.terminals.ghostty import a11y; "
                f"print(json.dumps(a11y.windows({self.pid})))"
            )
        )

    def watching(self) -> bool:
        """Whether a watcher runs on this Ghostty's state directory."""
        return bool(
            self._python(
                "from cc_tty.waiting import lock; print(json.dumps(lock.is_watching()))"
            )
        )

    def screenshot(self, name: str) -> Path:
        ARTIFACTS.mkdir(parents=True, exist_ok=True)
        path = ARTIFACTS / f"{name}.png"
        if LINUX:
            from PIL import ImageGrab

            ImageGrab.grab(xdisplay=self.env["DISPLAY"]).save(path)
        else:
            subprocess.run(["screencapture", "-x", str(path)], check=True, timeout=30)
        return path


# Unfocused panes keep their colors, so screenshots can be checked for both sides.
# No windows brought back by Ghostty itself after a crash: restore's job.
GHOSTTY_CONFIG = "unfocused-split-opacity = 1\nwindow-save-state = never\n"


def _write_ghostty_config(config_home: Path) -> None:
    config = config_home / "ghostty" / "config"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(GHOSTTY_CONFIG)


def color_share(screenshot: Path, color: str) -> float:
    """The share of the screenshot's pixels close to `color` (#rrggbb)."""
    from PIL import Image

    wanted = tuple(int(color[i : i + 2], 16) for i in (1, 3, 5))
    image = Image.open(screenshot).convert("RGB")
    image.thumbnail((400, 400))
    pixels = list(image.get_flattened_data())
    close = sum(1 for p in pixels if all(abs(a - b) <= 12 for a, b in zip(p, wanted)))
    return close / len(pixels)


def _test_env(desktop: dict[str, str], tmp: Path) -> tuple[Path, Path, dict[str, str]]:
    """A test's home, the directory its sessions report to, and the environment
    cc-tty and they run in."""
    home, out, fake_bin = tmp / "home", tmp / "out", tmp / "bin"
    for directory in (home, out, fake_bin):
        directory.mkdir()
    (fake_bin / "claude").symlink_to(HERE / "fake_claude.py")
    (fake_bin / "fake.json").write_text(
        json.dumps({"out": str(out), "home": str(home)})
    )
    (out / "colors.json").write_text("{}")
    env = dict(desktop)
    env.update(
        HOME=str(home),
        XDG_STATE_HOME=str(home / ".local" / "state"),
        XDG_CONFIG_HOME=str(home / ".config"),
        PATH=f"{fake_bin}{os.pathsep}{env.get('PATH', '')}",
        PYTHONPATH=str(PLUGIN / "src"),
        SHELL="/bin/bash",
    )
    return home, out, env


def _wait_for_the_watcher_to_stop(ghostty: Ghostty) -> None:
    """A watcher a test started stops by itself once the test's sessions are gone:
    the next test starts without it looking at its Ghostty."""
    with contextlib.suppress(AssertionError, subprocess.SubprocessError):
        wait_for(lambda: not ghostty.watching(), 30, "the watcher to stop")


def _ghostty_on_bus(env: dict[str, str] | None = None) -> bool:
    """Whether a Ghostty owns its name on the bus of `env`: the tests' own, which a
    test's isolated environment leaves out of the process's."""
    reply = subprocess.run(
        [
            "gdbus", "call", "--session", "--dest", "org.freedesktop.DBus",
            "--object-path", "/org/freedesktop/DBus",
            "--method", "org.freedesktop.DBus.NameHasOwner", "com.mitchellh.ghostty",
        ],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )  # fmt: skip
    return reply.stdout.strip() == "(true,)"


def _start_linux_ghostty(env: dict[str, str], log: IO[str]) -> subprocess.Popen[bytes]:
    ghostty = subprocess.Popen(
        ["ghostty", "--gtk-single-instance=true", "--initial-window=false"],
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    try:
        wait_for(lambda: _ghostty_on_bus(env), 30, "Ghostty on D-Bus")
    except AssertionError as error:
        ghostty.kill()
        ghostty.wait(10)
        pytest.fail(f"Ghostty did not start (exit {ghostty.returncode}): {error}")
    return ghostty


def _own_runtime_dir() -> str | None:
    """Why the run's runtime directory is not one of its own, if it is not. The
    private bus starts its own accessibility bus for Ghostty, whose socket goes in
    `$XDG_RUNTIME_DIR/at-spi/`: in the desktop's runtime directory, it takes the place
    of the desktop's and removes it as it stops, leaving every application started
    since unable to reach the desktop's accessibility bus."""
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not runtime:
        return "XDG_RUNTIME_DIR is not set"
    if (Path(runtime) / "bus").exists():
        return f"{runtime} holds a session bus: the desktop's runtime directory"
    return None


def _linux_desktop() -> Iterator[dict[str, str]]:
    for tool in ("ghostty", "Xvfb", "gdbus"):
        if shutil.which(tool) is None:
            pytest.fail(f"integration tests need {tool}")
    shared = _own_runtime_dir()
    if shared:
        pytest.fail(
            f"{shared}: run the integration tests as "
            '`XDG_RUNTIME_DIR="$(mktemp -d)" dbus-run-session -- …`, or the private '
            "bus's accessibility bus replaces the desktop's and removes it"
        )
    if _ghostty_on_bus():
        pytest.fail(
            "a Ghostty already owns this session bus: run the integration tests under "
            "`dbus-run-session`, never in a desktop session"
        )
    read_fd, write_fd = os.pipe()
    xvfb = subprocess.Popen(
        ["Xvfb", "-displayfd", str(write_fd), "-screen", "0", "1600x1000x24"],
        pass_fds=(write_fd,),
        stderr=subprocess.DEVNULL,
    )
    os.close(write_fd)
    with os.fdopen(read_fd) as display_pipe:
        display = display_pipe.readline().strip()
    env = _desktop_env()
    env.update(DISPLAY=f":{display}", GDK_BACKEND="x11", LIBGL_ALWAYS_SOFTWARE="1")
    env.pop("WAYLAND_DISPLAY", None)
    try:
        yield env
    finally:
        xvfb.terminate()
        xvfb.wait(10)


def _linux_ghostty(desktop: dict[str, str], tmp: Path, test: str) -> Iterator[Ghostty]:
    home, out, env = _test_env(desktop, tmp)
    _write_ghostty_config(home / ".config")

    log = (out / "ghostty.log").open("w")
    running: list[subprocess.Popen[bytes]] = []

    def restart() -> int:
        running[-1].kill()
        running[-1].wait(10)
        log.write("\n[ghostty killed]\n")
        wait_for(lambda: not _ghostty_on_bus(env), 15, "Ghostty to leave D-Bus")
        running.append(_start_linux_ghostty(env, log))
        return running[-1].pid

    ghostty = Ghostty(home=home, out=out, env=env, restart=restart)
    try:
        running.append(_start_linux_ghostty(env, log))
        ghostty.pid = running[-1].pid
        yield ghostty
    finally:
        if running:
            running[-1].terminate()
            try:
                running[-1].wait(10)
            except subprocess.TimeoutExpired:
                running[-1].kill()
                running[-1].wait(10)
            log.write(f"\n[ghostty exited with {running[-1].returncode}]\n")
        log.close()
        ARTIFACTS.mkdir(parents=True, exist_ok=True)
        shutil.copy(out / "ghostty.log", ARTIFACTS / f"ghostty-{test}.log")
        # The next test's Ghostty takes the name.
        wait_for(lambda: not _ghostty_on_bus(env), 15, "Ghostty to leave D-Bus")
        _wait_for_the_watcher_to_stop(ghostty)


def macos_ghostty_answers() -> bool:
    """Whether Ghostty runs and answers AppleScript (asking launches it)."""
    return (
        subprocess.run(
            ["osascript", "-e", 'tell application "Ghostty" to get version'],
            capture_output=True,
            check=False,
            timeout=30,
        ).returncode
        == 0
    )


def macos_ghostty_process() -> bool:
    return subprocess.run(["pgrep", "-x", "ghostty"], check=False).returncode == 0


def macos_ghostty_running() -> bool:
    """Whether Ghostty runs as AppleScript sees it (asking whether an application
    runs does not launch it)."""
    reply = subprocess.run(
        ["osascript", "-e", 'application "Ghostty" is running'],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    return reply.stdout.strip() == "true"


def open_macos_ghostty(desktop: dict[str, str]) -> None:
    # An application `open` starts inherits its environment: the desktop's, for
    # Ghostty to read the config written for it rather than look in a test's home.
    opened = subprocess.run(
        ["open", "/Applications/Ghostty.app"],
        capture_output=True,
        text=True,
        env=desktop,
    )
    if opened.returncode != 0:
        pytest.fail(f"cannot open Ghostty: {opened.stderr.strip()}")
    wait_for(macos_ghostty_answers, 60, "Ghostty to answer AppleScript")


def kill_macos_ghostty() -> None:
    """Kill Ghostty as a crash would, its tabs going down with it."""
    subprocess.run(["pkill", "-9", "-x", "ghostty"], check=False)
    wait_for(lambda: not macos_ghostty_process(), 15, "Ghostty to exit")


def _macos_desktop() -> Iterator[dict[str, str]]:
    if not os.environ.get("CI"):
        pytest.fail("macOS integration tests drive the machine's Ghostty: CI only")
    # The app reads the runner user's config, not the tests' HOME.
    _write_ghostty_config(Path.home() / ".config")
    yield _desktop_env()


def _macos_ghostty(desktop: dict[str, str], tmp: Path) -> Iterator[Ghostty]:
    home, out, env = _test_env(desktop, tmp)

    def restart() -> None:
        kill_macos_ghostty()
        open_macos_ghostty(desktop)

    ghostty = Ghostty(home=home, out=out, env=env, restart=restart)
    try:
        open_macos_ghostty(desktop)
        yield ghostty
    finally:
        kill_macos_ghostty()
        _wait_for_the_watcher_to_stop(ghostty)


def _desktop_env() -> dict[str, str]:
    return {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("CLAUDE", "GHOSTTY", "CC_TTY_CONFIG"))
    }


@pytest.fixture(scope="session")
def desktop() -> Iterator[dict[str, str]]:
    """What the run's Ghosttys share, as the environment they start in: the display
    they draw on (Linux), the session bus. Read before any test's own isolation
    changes the process's environment."""
    if LINUX:
        yield from _linux_desktop()
    elif MACOS:
        yield from _macos_desktop()
    else:
        pytest.skip("Ghostty integration tests run on Linux and macOS")


@pytest.fixture
def ghostty(
    desktop: dict[str, str],
    tmp_path_factory: pytest.TempPathFactory,
    request: pytest.FixtureRequest,
) -> Iterator[Ghostty]:
    tmp = tmp_path_factory.mktemp("ghostty")
    if LINUX:
        yield from _linux_ghostty(desktop, tmp, request.node.name)
    else:
        yield from _macos_ghostty(desktop, tmp)
