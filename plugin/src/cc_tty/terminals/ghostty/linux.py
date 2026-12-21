"""Ghostty on Linux (GTK): `ghostty +new-tab` / `+new-window` and D-Bus.

What works on Ghostty 1.4 GTK, and the traps around it:
- `ghostty +new-tab -e CMD` / `+new-window -e CMD` run CMD. The equivalent D-Bus
  actions (`new-tab`, `new-window-command`) run a command only after a `-e` among
  their arguments, as the CLI sends it, and ignore one without.
- `+new-tab --surface-id=ID` opens the tab in the window of terminal ID, whichever
  window has the focus, after that window's selected tab. Without it, the
  `GHOSTTY_SURFACE_ID` of its environment stands for ID, and outside a terminal the
  focused window takes the tab. A new window does not reliably get focus.
- A tab only spawns its process once it has been shown: a new tab is selected as it
  opens, and the next one opened before it starts hides it.
- The D-Bus `split-*` actions of a window take no command: they open `command` of the
  config, which `reload-config` re-reads.

So filling a new window takes a bootstrap script run as the window's first tab: it
opens each sibling tab in its own window and lets it show long enough to start.
And a pane running a command takes a config file Ghostty includes
(`config-file = ?<state dir>/ghostty-pane.conf`, added by `setup`, which the
session-start hook runs):
for the split's instant it sets `command` to a dispatcher script that runs the
pending pane once. A split killed midway leaves that `command` in place: the
dispatcher then gives every new terminal a login shell, until the session-start
hook (or `setup`) puts the idle config back.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import signal
import subprocess
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path

from cc_tty import (
    bindings,
    dbus,
    idle,
    layout,
    locks,
    procs,
    registry,
    runs,
    sessions,
    state,
)
from cc_tty.sessions import Session
from cc_tty.terminals import (
    Beside,
    Error,
    SplitDirection,
    Target,
    Unresponsive,
    Unsupported,
)
from cc_tty.terminals.ghostty import a11y

DBUS_NAME = "com.mitchellh.ghostty"
DBUS_PATH = "/com/mitchellh/ghostty"
TAB_START_DELAY = 0.7
PANE_START_TIMEOUT = 10.0
# An `Activate` returns once Ghostty's main loop takes it; `ghostty +new-tab` first
# starts the binary, then makes the same call.
GDBUS_TIMEOUT = 5.0
GHOSTTY_TIMEOUT = 10.0
# Under the mod's 60 s limit on a cc-tty command.
PANE_LOCK_TIMEOUT = 30.0
# What the included config holds between splits: splits reload the config, and
# Ghostty would otherwise toast each reload.
PANE_CONFIG_IDLE = "app-notifications = no-config-reload\n"


def pane_config() -> Path:
    return registry.state_dir() / "ghostty-pane.conf"


def pane_dispatcher() -> Path:
    return registry.state_dir() / "ghostty-pane.sh"


def pending_pane() -> Path:
    return registry.state_dir() / "pane-pending.sh"


def dispatcher_script() -> str:
    """What a terminal runs while the pane config holds a `command`: the pending
    pane, taken by renaming it (one terminal only) and run unless its deadline is
    past; else a login shell. The pending pane is sh: a login shell of another kind
    (fish) hands it to sh, through the environment, as no shell expands inside
    single quotes."""
    pending = shlex.quote(str(pending_pane()))
    return f"""#!/bin/sh
pending={pending}
taken="$pending.$$"
if mv -f -- "$pending" "$taken" 2>/dev/null; then
    read -r _ _ until < "$taken"
    if [ "$(date +%s)" -le "${{until:-0}}" ] 2>/dev/null; then
        case "${{SHELL##*/}}" in
            sh|bash|zsh|dash|ksh|"") exec "${{SHELL:-/bin/sh}}" -l "$taken" ;;
        esac
        CC_TTY_PANE="$taken" exec "$SHELL" -l -c \\
            "exec /bin/sh -c 'exec /bin/sh \\"\\$CC_TTY_PANE\\"'"
    fi
    rm -f -- "$taken"
fi
exec "${{SHELL:-/bin/sh}}" -l
"""


def _write_pane_dispatcher() -> None:
    state.write_text(pane_dispatcher(), dispatcher_script(), mode=state.SCRIPT_MODE)


def pane_config_left_set() -> bool:
    """Whether the pane config holds a split's `command`: one under way, or one a
    killed split never put back."""
    try:
        return pane_config().read_text() != PANE_CONFIG_IDLE
    except OSError:
        return False


def include_line() -> str:
    return f"config-file = ?{pane_config()}"


def ghostty_config_files() -> list[Path]:
    """Ghostty's own config files, the first existing one first (1.3+ reads
    `config.ghostty` before `config`)."""
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return [base / "ghostty" / "config.ghostty", base / "ghostty" / "config"]


def pane_config_included() -> bool:
    for path in ghostty_config_files():
        try:
            if include_line() in path.read_text().splitlines():
                return True
        except OSError:
            continue
    return False


def include_pane_config() -> Path:
    """Add the include line to Ghostty's config (once); returns the file changed."""
    existing = [p for p in ghostty_config_files() if p.exists()]
    path = existing[0] if existing else ghostty_config_files()[-1]
    path.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(pane_config(), PANE_CONFIG_IDLE)
    _write_pane_dispatcher()
    if not pane_config_included():
        text = path.read_text() if path.exists() else ""
        separator = "" if not text or text.endswith("\n") else "\n"
        comment = "# cc-tty: lets it open panes running a command (cc-tty split)"
        path.write_text(f"{text}{separator}{comment}\n{include_line()}\n")
    return path


def _run(
    argv: list[str],
    timeout: float,
    doing: str,
    check: bool = True,
    *,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a `gdbus` or `ghostty` call, its failure told in one line."""
    try:
        return subprocess.run(
            argv, capture_output=True, text=True, timeout=timeout, check=check, env=env
        )
    except subprocess.TimeoutExpired as error:
        raise Unresponsive(
            f"Ghostty did not answer {doing} within {timeout:g} s"
        ) from error
    except subprocess.CalledProcessError as error:
        lines = (error.stderr or "").strip().splitlines()
        why = lines[-1] if lines else f"exit status {error.returncode}"
        raise Error(f"{doing} failed: {why}") from error
    except OSError as error:
        raise Error(f"{doing}: cannot run {argv[0]}: {error.strerror}") from error


def _gdbus_activate(object_path: str, action: str, parameter: str = "[]") -> None:
    _run(
        [
            "gdbus", "call", "--session", "--dest", DBUS_NAME,
            "--object-path", object_path, "--method", "org.gtk.Actions.Activate",
            action, parameter, "{}",
        ],
        GDBUS_TIMEOUT,
        f"Ghostty's {action}",
    )  # fmt: skip


_ghostty: tuple[int, str | None] | None = None


def terminal_pid() -> int | None:
    """The pid of the Ghostty owning its D-Bus name, asked once, then kept while
    that process lives."""
    global _ghostty
    if _ghostty is not None and procs.is_alive(*_ghostty):
        return _ghostty[0]
    pid = _owner_pid()
    _ghostty = (pid, procs.proc_start(pid)) if pid is not None else None
    return pid


def _owner_pid() -> int | None:
    try:
        return dbus.call_uint(
            "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
            "GetConnectionUnixProcessID", DBUS_NAME,
        )  # fmt: skip
    except dbus.Refused:
        return None
    except dbus.Error:
        pass
    try:
        done = _run(
            [
                "gdbus", "call", "--session", "--dest", "org.freedesktop.DBus",
                "--object-path", "/org/freedesktop/DBus",
                "--method", "org.freedesktop.DBus.GetConnectionUnixProcessID",
                DBUS_NAME,
            ],
            GDBUS_TIMEOUT,
            "the bus's GetConnectionUnixProcessID",
            check=False,
        )  # fmt: skip
    except Error:
        return None
    match = re.search(r"\d+", done.stdout.split()[-1]) if done.stdout else None
    return int(match.group()) if done.returncode == 0 and match else None


def window_paths() -> list[str]:
    """Ghostty's window objects, in creation order."""
    try:
        done = _run(
            [
                "gdbus", "introspect", "--session", "--dest", DBUS_NAME,
                "--object-path", f"{DBUS_PATH}/window",
            ],
            GDBUS_TIMEOUT,
            "the introspection of Ghostty's windows",
            check=False,
        )  # fmt: skip
    except Error:
        return []
    numbers = sorted(int(n) for n in re.findall(r"node (\d+)", done.stdout))
    return [f"{DBUS_PATH}/window/{n}" for n in numbers]


def accessible_windows(
    with_tabs: bool = True, confirm_active: bool = False
) -> list[dict[str, object]] | None:
    """Ghostty's windows from the accessibility tree, with their tabs, or None where
    it cannot be read (no accessibility bus)."""
    pid = terminal_pid()
    return None if pid is None else a11y.windows(pid, with_tabs, confirm_active)


def active_window_path() -> str:
    paths = window_paths()
    if len(paths) == 1:
        return paths[0]
    windows = accessible_windows(with_tabs=False)
    if windows is None or len(windows) != len(paths):
        why = a11y.unreachable() if windows is None else None
        if why:
            raise Unsupported(f"cannot tell which Ghostty window is active: {why}")
        raise Unsupported(
            "cannot tell which Ghostty window is active: the accessibility bus "
            "does not answer"
        )
    for path, window in zip(paths, windows):
        if window.get("active"):
            return path
    raise Unsupported("no Ghostty window is active")


@contextmanager
def _pane_lock(timeout: float = PANE_LOCK_TIMEOUT) -> Iterator[None]:
    try:
        with locks.exclusive(registry.state_dir() / "ghostty-pane.lock", timeout):
            yield
    except locks.Held:
        raise Error(f"another split is still under way after {timeout:g} s") from None


def repair_pane_config() -> bool:
    """Put the idle pane config back when a split killed midway left its `command`
    there, which Ghostty would run in every new terminal; False when there is
    nothing to repair or a split runs."""
    if not pane_config_left_set():
        return False
    try:
        with _pane_lock(timeout=0):
            if not pane_config_left_set():
                return False
            state.write_text(pane_config(), PANE_CONFIG_IDLE)
            pending_pane().unlink(missing_ok=True)
    except Error:
        return False
    if terminal_pid() is not None:
        with suppress(Error):
            _gdbus_activate(DBUS_PATH, "reload-config")
    return True


CALLER_FOCUS_DELAY = 0.3


def _caller_surface() -> str | None:
    if os.getenv("CODEX_THREAD_ID"):
        if caller := sessions.codex_caller():
            return caller.terminal_id
        if local := procs.codex_tui():
            return procs.environ_var(local[0], "GHOSTTY_SURFACE_ID") or os.getenv(
                "GHOSTTY_SURFACE_ID"
            )
        if procs.codex_server():
            # The daemon inherits its first client's surface. An untracked
            # client is identifiable only heuristically, by the caller's cwd.
            surfaces = procs.shared_codex_surfaces(Path.cwd())
            return surfaces.pop() if len(surfaces) == 1 else None
    if surface := os.environ.get("GHOSTTY_SURFACE_ID"):
        return surface
    claude_pid = procs.find_claude_pid()
    return procs.environ_var(claude_pid, "GHOSTTY_SURFACE_ID") if claude_pid else None


def _caller_tab_title(surface: str) -> str | None:
    caller = next((s for s in sessions.live() if s.terminal_id == surface), None)
    return layout.tab_title(caller) if caller else None


def _known_tab_surface(title: str) -> str | None:
    """The surface of the tab titled `title` when it is one cc-tty can tell by
    title (a named Claude session, a command tab): neither D-Bus nor the
    accessibility tree gives a tab's surface."""
    key = layout.title_key(title)
    if title.lstrip().startswith(runs.TITLE_PREFIX.strip()):
        found = {
            r.terminal_id
            for r in runs.live("command")
            if layout.title_key(r.name) == key and r.terminal_id
        }
    else:
        found = {
            s.terminal_id
            for s in sessions.live()
            if s.name and layout.title_key(s.name) == key and s.terminal_id
        }
    return found.pop() if len(found) == 1 else None


def _focused_known_surface() -> str | None:
    """The surface of the active window's focused tab (the window takes its title),
    when cc-tty can tell it."""
    active = [w for w in accessible_windows(with_tabs=False) or [] if w.get("active")]
    if len(active) != 1:
        return None
    return _known_tab_surface(str(active[0].get("title") or ""))


def _take_back(pending: Path) -> bool:
    """Whether the pending pane was still there, taken from under the dispatcher
    (its `mv` now fails): no terminal ran it, and none will."""
    try:
        pending.unlink()
    except FileNotFoundError:
        return False
    return True


def _shell_argv(command: str) -> list[str]:
    return [os.environ.get("SHELL") or "bash", "-lc", command]


def present_surface_command() -> str:
    return (
        f"gdbus call --session --dest {DBUS_NAME} --object-path {DBUS_PATH} "
        "--method org.gtk.Actions.Activate present-surface "
        '"[<uint64 $(printf %u "$GHOSTTY_SURFACE_ID")>]" "{}" >/dev/null'
    )


def bootstrap_script(commands: Sequence[str], done: Path | None = None) -> str:
    """The first tab of a new window: opens its sibling tabs, then runs its own
    command; touches `done` once the siblings are open."""
    first, *others = commands
    lines = ["#!/usr/bin/env bash", 'rm -f -- "$0"']
    for command in others:
        tab_argv = " ".join(shlex.quote(a) for a in _shell_argv(command))
        lines += [
            f'ghostty +new-tab --surface-id="$GHOSTTY_SURFACE_ID" -e {tab_argv}',
            f"sleep {TAB_START_DELAY}",
        ]
    if done is not None:
        lines.append(f"(umask 077; : > {shlex.quote(str(done))})")
    lines += [present_surface_command(), f"exec {shlex.join(_shell_argv(first))}", ""]
    return "\n".join(lines)


class LinuxBackend:
    name = "Ghostty (GTK, D-Bus)"

    def available(self) -> bool:
        return self.missing() is None

    def missing(self) -> str | None:
        absent = [c for c in ("ghostty", "gdbus") if shutil.which(c) is None]
        return f"{' and '.join(absent)} not found" if absent else None

    def setup(self) -> list[str]:
        done = []
        if repair_pane_config():
            done.append(
                f"Emptied the `command` an interrupted split left in {pane_config()}."
            )
        if not pane_config_included():
            done.append(f"Added `{include_line()}` to {include_pane_config()}.")
        return done

    def _new_tab(self, command: str, beside: str | None) -> None:
        into = [f"--surface-id={beside}"] if beside else []
        # Ghostty otherwise implicitly uses the daemon's inherited surface.
        env = os.environ.copy()
        env.pop("GHOSTTY_SURFACE_ID", None)
        _run(
            ["ghostty", "+new-tab", *into, "-e", *_shell_argv(command)],
            GHOSTTY_TIMEOUT,
            "ghostty +new-tab",
            env=env,
        )

    def open_tabs(self, commands: Sequence[str], target: Target) -> None:
        if target == "current-window":
            caller = _caller_surface()
            for command in commands:
                self._new_tab(command, caller)
                time.sleep(TAB_START_DELAY)
            return
        stem = registry.state_dir() / "plans" / f"restore-{time.time_ns()}"
        script, done = stem.with_suffix(".sh"), stem.with_suffix(".done")
        state.write_text(
            script, bootstrap_script(commands, done), mode=state.SCRIPT_MODE
        )
        _run(
            ["ghostty", "+new-window", "-e", "bash", str(script)],
            GHOSTTY_TIMEOUT,
            "ghostty +new-window",
        )
        # Panes go into these tabs, and the window's last step brings its first tab
        # back: let it fill up before anything else opens.
        deadline = time.monotonic() + 5 + TAB_START_DELAY * len(commands)
        while not done.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        done.unlink(missing_ok=True)

    def split(
        self, command: str, direction: SplitDirection, beside: Beside | None = None
    ) -> None:
        if not pane_config_included():
            raise Unsupported(
                "Ghostty on Linux opens panes running a command through a config "
                "file it includes: run `cc-tty setup` once"
            )
        with _pane_lock():
            surface = beside.surface_id if beside else _caller_surface()
            previous = _focused_known_surface() if surface else None
            if surface:
                self.present_surface(surface)
                time.sleep(0.3)
            window = active_window_path()
            _write_pane_dispatcher()
            pending = pending_pane()
            deadline = time.monotonic() + PANE_START_TIMEOUT
            # A second past the wait, whatever the rounding: a terminal taking the
            # script as the wait ends still runs it.
            until = int(time.time() + PANE_START_TIMEOUT) + 1
            state.write_text(pending, f'# until {until}\nrm -f -- "$0"\n{command}\n')
            dispatch = shlex.join(["/bin/sh", str(pane_dispatcher())])
            state.write_text(pane_config(), f"{PANE_CONFIG_IDLE}command = {dispatch}\n")
            try:
                _gdbus_activate(DBUS_PATH, "reload-config")
                # A split goes to the window's focused tab: bring this session's back,
                # in case the user switched tabs since, right before splitting.
                if surface:
                    self.present_surface(surface)
                _gdbus_activate(window, f"split-{direction}")
                while pending.exists() and time.monotonic() < deadline:
                    time.sleep(0.1)
                if _take_back(pending):
                    raise Error(
                        f"no pane ran the command within {PANE_START_TIMEOUT:g} s "
                        "of the split: a pane Ghostty opened anyway does not run it"
                    )
                if previous and previous != surface:
                    self.present_surface(previous)
            finally:
                pending.unlink(missing_ok=True)
                state.write_text(pane_config(), PANE_CONFIG_IDLE)
                # The split's own error, if any, is the one to tell.
                with suppress(Error):
                    _gdbus_activate(DBUS_PATH, "reload-config")

    def equalize_splits(self, beside: Beside) -> bool:
        # Ghostty's D-Bus window actions have no `equalize_splits`.
        return False

    def layout(self) -> list[list[str]]:
        layout = []
        for window in accessible_windows() or []:
            tabs = window.get("tabs")
            titles = [str(t) for t in tabs] if isinstance(tabs, list) else []
            # A window with one tab may show no tab bar: its title is the tab's.
            layout.append(titles or [str(window.get("title") or "")])
        return layout

    def source_active(self, title: str, started: float) -> bool:
        # Complete every accessibility query before reading Mutter's idle
        # clock. Both watches remain armed until we present the surface.
        if self.focused_title() != title:
            return False
        quiet = idle.mutter_seconds()
        return quiet > time.monotonic() - started + 0.001

    def focused_title(self) -> str | None:
        windows = accessible_windows(with_tabs=False, confirm_active=True)
        active = [w for w in windows or [] if w.get("active")]
        if len(active) != 1:
            return None
        return str(active[0].get("title") or "") or None

    def caller_window_tabs(self) -> int | None:
        surface = _caller_surface()
        if surface is None:
            return None
        windows = self.layout()
        if len(windows) == 1:
            return len(windows[0])
        title = _caller_tab_title(surface)
        if not title:
            return None
        key = layout.title_key(title)
        holding = [w for w in windows for t in w if layout.title_key(t) == key]
        return len(holding[0]) if len(holding) == 1 else None

    def present_surface(self, surface_id: str) -> None:
        _gdbus_activate(
            DBUS_PATH, "present-surface", f"[<uint64 {int(surface_id, 16)}>]"
        )

    def focus_caller(self) -> bool:
        surface = _caller_surface()
        if surface:
            self.present_surface(surface)
            # Presenting is asynchronous: a `+new-tab` right after it would open after
            # the tab selected before.
            time.sleep(CALLER_FOCUS_DELAY)
        return bool(surface)

    def focus(
        self,
        session: Session,
        *,
        allowed: Callable[[], str | None] | None = None,
        still_current: Callable[[], bool] | None = None,
    ) -> bool:
        if not session.terminal_id or not bindings.confirm(session):
            return False
        try:
            with ExitStack() as stack:
                if allowed:
                    input_seen = stack.enter_context(idle.watch_input())
                    lost_focus = stack.enter_context(a11y.watch_focus(terminal_pid()))
                    if not allowed() or lost_focus() or input_seen():
                        return False
                if still_current and not still_current():
                    return False
                self.present_surface(session.terminal_id)
        except (Error, dbus.Error, OSError):
            return False
        return True

    def close(self, session: Session, closing: Callable[[], None]) -> bool:
        tab = procs.tab_processes(session.pid)
        if not tab:
            return False
        closing()
        # The tab's processes go first, so none of them runs on (e.g. into a new
        # shell) once Claude has exited. SIGHUP, as closing the tab would send: an
        # editor Claude runs inside saves what it can, where SIGKILL would lose it.
        # A shell passes SIGHUP on to its jobs: the next one may be gone already.
        for pid, signum in [
            *((pid, signal.SIGHUP) for pid in reversed(tab)),
            (session.pid, signal.SIGTERM),
        ]:
            with suppress(ProcessLookupError):
                os.kill(pid, signum)
        return True
