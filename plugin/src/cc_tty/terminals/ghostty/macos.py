"""Ghostty on macOS: its AppleScript dictionary (Ghostty 1.3+).

Scripts take their values as `osascript` arguments (`on run argv`), never spliced
into the script text. macOS asks once (Automation permission) before a process may
control Ghostty; `macos-applescript = false` in Ghostty's config turns it off.

AppleScript launches an application it sends a command to: every script but the one
opening tabs first returns an empty answer when Ghostty is not running, which reads
as nothing found.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import textwrap
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from cc_tty import bindings, codex, codex_tabs, layout, procs, sessions
from cc_tty.sessions import Session
from cc_tty.terminals import (
    Beside,
    Error,
    SplitDirection,
    Target,
    Unresponsive,
    Unsupported,
)

APP_PATHS = (
    Path("/Applications/Ghostty.app"),
    Path.home() / "Applications/Ghostty.app",
)
TIMEOUT_SECONDS = 30
# errAEEventNotPermitted, errAEEventWouldRequireUserConsent.
AUTOMATION_REFUSED = ("(-1743)", "(-1744)")
# The id passed for a terminal that was not found: none has it, so nothing is split.
NO_TERMINAL = "none"
# Asking whether an application runs does not launch it.
NOT_RUNNING_GUARD = 'if application "Ghostty" is not running then return ""'


def _script(body: str, launches: bool = False) -> str:
    """An `on run argv` script around `body`, which, unless it `launches` Ghostty,
    answers nothing when Ghostty is not running."""
    lines = textwrap.dedent(body).strip("\n").splitlines()
    if not launches:
        lines.insert(0, NOT_RUNNING_GUARD)
    inner = "\n".join(f"    {line}" if line else "" for line in lines)
    return f"on run argv\n{inner}\nend run\n"


OPEN_TABS = _script(
    """
tell application "Ghostty"
    set targetWindow to missing value
    if (item 1 of argv) is "current-window" and (count of windows) > 0 then
        set targetWindow to front window
    end if
    repeat with i from 2 to count of argv
        set cfg to new surface configuration
        set command of cfg to item i of argv
        if targetWindow is missing value then
            set targetWindow to new window with configuration cfg
        else
            new tab in targetWindow with configuration cfg
        end if
    end repeat
    activate
end tell
""",
    launches=True,
)

SPLIT = _script(
    """
tell application "Ghostty"
    set cfg to new surface configuration
    set command of cfg to item 2 of argv
    set previous to focused terminal of selected tab of front window
    set current to missing value
    if (item 3 of argv) is "" then
        set current to previous
    else
        repeat with term in terminals
            if (id of term as text) is (item 3 of argv) then
                set current to contents of term
            end if
        end repeat
    end if
    if current is missing value then return "gone"
    set wanted to item 1 of argv
    if wanted is "right" then
        split current direction right with configuration cfg
    else if wanted is "left" then
        split current direction left with configuration cfg
    else if wanted is "down" then
        split current direction down with configuration cfg
    else
        split current direction up with configuration cfg
    end if
    if (id of previous as text) is not (id of current as text) then focus previous
end tell
return "ok"
"""
)

ON_TERMINAL_ACTION = _script(
    """
tell application "Ghostty"
    repeat with term in terminals
        if (id of term as text) is (item 1 of argv) then
            perform action (item 2 of argv) on term
            return "ok"
        end if
    end repeat
end tell
return ""
"""
)

# Ghostty 1.4 exposes the terminal device. Keep the query separate so an
# older dictionary can still compile the scripts used by Claude Code.
VERSION = _script('tell application "Ghostty" to get version')


LIST_TERMINAL_TTYS = _script(
    """
set sep to character id 9
set out to ""
tell application "Ghostty"
    repeat with term in terminals
        set out to out & (id of term as text) & sep & (tty of term) & linefeed
    end repeat
end tell
return out
"""
)


LIST_TERMINALS = _script(
    """
set sep to character id 9
set out to ""
tell application "Ghostty"
    repeat with w in windows
        repeat with t in tabs of w
            repeat with term in terminals of t
                set wd to working directory of term
                if wd is missing value then set wd to ""
                set out to out & (id of term as text) & sep & (name of term) ¬
                    & sep & wd & linefeed
            end repeat
        end repeat
    end repeat
end tell
return out
"""
)

LAYOUT = _script(
    """
set sep to character id 9
set out to ""
tell application "Ghostty"
    set w to 0
    repeat with win in windows
        set w to w + 1
        repeat with t in tabs of win
            repeat with term in terminals of t
                set out to out & w & sep & (name of term) & linefeed
            end repeat
        end repeat
    end repeat
end tell
return out
"""
)

WINDOW_TAB_COUNT = _script(
    """
tell application "Ghostty"
    repeat with w in windows
        repeat with t in tabs of w
            repeat with term in terminals of t
                if (id of term as text) is (item 1 of argv) then
                    return count of tabs of w
                end if
            end repeat
        end repeat
    end repeat
end tell
return ""
"""
)

# `focus` alone selects the terminal but leaves its window behind the front one.
# Resolve a shared target before the watcher checks the desktop. Avoid
# walking every tab again between that decision and the focus request.
FOCUS_AT = _script(
    """
set wi to (item 2 of argv) as integer
set ti to (item 3 of argv) as integer
set si to (item 4 of argv) as integer
tell application "Ghostty"
    set w to window wi
    set t to tab ti of w
    set term to terminal si of t
    if (id of term as text) is not (item 1 of argv) then return ""
    if not frontmost then return ""
    if (name of front window as text) is not (item 5 of argv) then return ""
    activate window w
    select tab t
    focus term
    activate
end tell
return "ok"
"""
)

ON_TERMINAL = _script(
    """
tell application "Ghostty"
    if (item 1 of argv) is "focus" or (item 1 of argv) is "locate" then
        set wi to 0
        repeat with w in windows
            set wi to wi + 1
            set ti to 0
            repeat with t in tabs of w
                set ti to ti + 1
                set si to 0
                repeat with term in terminals of t
                    set si to si + 1
                    if (id of term as text) is (item 2 of argv) then
                        if (item 1 of argv) is "locate" then
                            set sep to character id 9
                            return (wi as text) & sep & ti & sep & si
                        end if
                        activate window w
                        select tab t
                        focus term
                        activate
                        return "ok"
                    end if
                end repeat
            end repeat
        end repeat
    else
        repeat with term in terminals
            if (id of term as text) is (item 2 of argv) then
                close term
                return "ok"
            end if
        end repeat
    end if
end tell
return ""
"""
)


@dataclass(frozen=True)
class Terminal:
    id: str
    name: str
    working_directory: str

    @property
    def title(self) -> str:
        return layout.title_key(self.name)


FOCUSED_TITLE = _script(
    """
tell application "Ghostty"
    if not frontmost then return ""
    return name of front window
end tell
"""
)


def osascript(script: str, *args: str) -> str:
    """Run a script, its failure told in one line."""
    try:
        done = subprocess.run(
            ["osascript", "-", *args],
            input=script,
            capture_output=True,
            text=True,
            timeout=TIMEOUT_SECONDS,
            check=True,
        )
    except subprocess.TimeoutExpired as error:
        raise Unresponsive(
            f"Ghostty did not answer AppleScript within {TIMEOUT_SECONDS} s (macOS "
            "may be waiting for an answer to its Automation prompt)"
        ) from error
    except subprocess.CalledProcessError as error:
        raise Error(_failure(error.stderr or "", error.returncode)) from error
    except OSError as error:
        raise Error(f"cannot run osascript: {error.strerror}") from error
    if script == FOCUSED_TITLE:
        return done.stdout.removesuffix("\n")
    return done.stdout.strip()


def _failure(stderr: str, status: int) -> str:
    lines = stderr.strip().splitlines()
    why = lines[-1] if lines else f"exit status {status}"
    if any(code in why for code in AUTOMATION_REFUSED):
        return (
            "macOS does not allow controlling Ghostty from here: grant the "
            "Automation permission in System Settings > Privacy & Security"
        )
    # `35:41: execution error: Ghostty got an error: … (-1728)`
    why = re.sub(r"^.*?execution error: ", "", why)
    return f"Ghostty's AppleScript failed: {why}"


def parse_terminals(listing: str) -> list[Terminal]:
    """The terminals listed, one per line: id, name and working directory, which a
    terminal whose shell has not told it yet lacks."""
    terminals = []
    for line in listing.splitlines():
        parts = line.split("\t")
        if len(parts) == 2:
            parts.append("")
        if len(parts) == 3:
            terminals.append(Terminal(*parts))
    return terminals


def _same_dir(a: str, b: str) -> bool:
    return bool(a) and bool(b) and os.path.realpath(a) == os.path.realpath(b)


def find_terminal(terminals: Sequence[Terminal], session: Session) -> Terminal | None:
    """The terminal showing `session`: by its name in the title, else the only
    terminal in its directory."""
    # Codex names are CLI aliases. Its TUI chooses the actual tab title.
    if session.agent == "codex":
        return None
    if session.name:
        named = [t for t in terminals if t.title == layout.title_key(session.name)]
        if len(named) == 1:
            return named[0]
    in_dir = [t for t in terminals if _same_dir(t.working_directory, session.cwd)]
    return in_dir[0] if len(in_dir) == 1 else None


def _to_split(
    terminals: Sequence[Terminal], beside: Beside | None, caller: Session | None
) -> tuple[Terminal | None, str]:
    """The terminal a split is asked for, `beside` else the calling session's, and
    what to say when it is not there."""
    if beside is not None:
        titled = [t for t in terminals if t.title == beside.title]
        if len(titled) > 1:
            return None, (
                f"cannot split beside '{beside.title}': {len(titled)} terminals "
                "have this title"
            )
        missing = f"cannot split beside '{beside.title}': no terminal has this title"
        return (titled[0] if titled else None), missing
    assert caller is not None
    return find_terminal(terminals, caller), (
        "cannot tell which terminal runs the session "
        f"'{caller.name or caller.cwd}': nothing was split"
    )


def _shell_command(command: str) -> str:
    return shlex.join([os.environ.get("SHELL") or "/bin/zsh", "-lc", command])


class MacOSBackend:
    name = "Ghostty (macOS, AppleScript)"

    def available(self) -> bool:
        return self.missing() is None

    def missing(self) -> str | None:
        if shutil.which("osascript") is None:
            return "osascript not found"
        if not any(p.exists() for p in APP_PATHS):
            return "Ghostty.app not found in " + " or ".join(map(str, APP_PATHS))
        return None

    def setup(self) -> list[str]:
        return []

    def open_tabs(self, commands: Sequence[str], target: Target) -> None:
        osascript(OPEN_TABS, target, *(_shell_command(c) for c in commands))

    def split(
        self, command: str, direction: SplitDirection, beside: Beside | None = None
    ) -> None:
        """Splits `beside`, else the calling session's terminal, and gives the focus
        back to the terminal that had it; the focused terminal when no session in
        Ghostty calls."""
        target, missing = "", ""
        caller = None if beside else self._caller()
        if beside or caller:
            listed = self.terminals()
            found, missing = _to_split(listed, beside, caller)
            elsewhere = caller is not None and not caller.in_supported_terminal
            if found is None and listed and not elsewhere:
                raise Error(missing)
            # With no terminal listed, the script tells a Ghostty that is not running
            # from one that has not this terminal.
            if found or not elsewhere:
                target = found.id if found else NO_TERMINAL
        done = osascript(SPLIT, direction, _shell_command(command), target)
        if done == "gone":
            raise Error(missing)
        if done != "ok":
            raise Unsupported("Ghostty is not running")

    def equalize_splits(self, beside: Beside) -> bool:
        terminal = self._titled(beside.title)
        if terminal is None:
            return False
        return osascript(ON_TERMINAL_ACTION, terminal.id, "equalize_splits") == "ok"

    def _titled(self, title: str) -> Terminal | None:
        found = [t for t in self.terminals() if t.title == layout.title_key(title)]
        return found[0] if len(found) == 1 else None

    def _caller(self) -> Session | None:
        claude_pid = procs.find_claude_pid()
        return next((s for s in sessions.live() if s.pid == claude_pid), None)

    def _caller_terminal(self) -> Terminal | None:
        if codex_session := sessions.codex_caller():
            try:
                return self._target(codex_session)
            except Unresponsive:
                raise
            except Error:
                # 1.3 has no tty property: the calling tab cannot be told.
                return None
        caller = self._caller()
        return find_terminal(self.terminals(), caller) if caller else None

    def terminals(self) -> list[Terminal]:
        return parse_terminals(osascript(LIST_TERMINALS))

    def focus_caller(self) -> bool:
        caller = self._caller_terminal()
        return caller is not None and osascript(ON_TERMINAL, "focus", caller.id) == "ok"

    def caller_window_tabs(self) -> int | None:
        caller = self._caller_terminal()
        if caller is None:
            return None
        count = osascript(WINDOW_TAB_COUNT, caller.id)
        return int(count) if count.isdigit() else None

    def _target(self, session: Session, *, closing: bool = False) -> Terminal | None:
        # A Codex title can even collide with a Claude session name. In
        # mixed terminals use the device on both sides, independent of titles.
        if session.agent != "codex" and not codex.live():
            return find_terminal(self.terminals(), session)
        device = bindings.terminal_device(session)
        if not device:
            return None
        try:
            listing = osascript(LIST_TERMINAL_TTYS)
        except Unresponsive:
            raise
        except Error:
            # 1.3 has no tty property. Only allow the older resolver
            # for non-destructive Claude focus on that version. Returning
            # None for close lets the CLI stop just the selected process.
            if session.agent == "codex" or not re.match(
                r"^1\.3(?:\.|$)", osascript(VERSION)
            ):
                raise
            return None if closing else find_terminal(self.terminals(), session)
        ids = [
            row.partition("\t")[0]
            for row in listing.splitlines()
            if row.partition("\t")[2] == device
        ]
        if len(ids) != 1 or not ids[0]:
            return None
        if not bindings.confirm(session):
            return None
        if session.agent == "codex" and not codex_tabs.still_runs(
            session.pid, session.session_id
        ):
            return None
        return Terminal(ids[0], "", "")

    def focus(
        self,
        session: Session,
        *,
        allowed: Callable[[], str | None] | None = None,
        still_current: Callable[[], bool] | None = None,
    ) -> bool:
        try:
            terminal = self._target(session)
            if terminal is None or (still_current and not still_current()):
                return False
            if allowed:
                position = osascript(ON_TERMINAL, "locate", terminal.id).split("\t")
                if (
                    len(position) != 3
                    or not all(i.isdigit() for i in position)
                    or not (source := allowed())
                ):
                    return False
                return osascript(FOCUS_AT, terminal.id, *position, source) == "ok"
            return osascript(ON_TERMINAL, "focus", terminal.id) == "ok"
        except Error:
            return False

    def layout(self) -> list[list[str]]:
        try:
            listing = osascript(LAYOUT)
        except Error:
            return []
        windows: dict[str, list[str]] = {}
        for line in listing.splitlines():
            window, _, name = line.partition("\t")
            windows.setdefault(window, []).append(name)
        return list(windows.values())

    def close(self, session: Session, closing: Callable[[], None]) -> bool:
        terminal = self._target(session, closing=True)
        if terminal is None:
            return False
        closing()
        return osascript(ON_TERMINAL, "close", terminal.id) == "ok"

    def source_active(self, title: str, started: float) -> bool:
        # FOCUS_AT checks the exact title in the dispatch script.
        return True

    def focused_title(self) -> str | None:
        try:
            return osascript(FOCUSED_TITLE) or None
        except Error:
            return None
