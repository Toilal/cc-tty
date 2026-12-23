from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

from cc_tty import (
    __version__,
    attention,
    claude,
    codex,
    codex_config,
    codex_setup,
    idle,
    layout,
    redact,
    registry,
    runs,
    sessions,
    terminals,
)
from cc_tty.waiting import files, lock, watcher

OK, WARN, FAIL = "ok", "warn", "FAIL"
MACOS_MIN_VERSION = (1, 3)
LINUX_MIN_VERSION = (1, 4)
# The engine API the mod needs (band, naming, hand-over); README's requirements too.
MIN_CLAUDE_CODE = (2, 1, 332)


@dataclass
class Check:
    status: str
    label: str
    detail: str = ""


def _run(argv: list[str]) -> str | None:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def _version(text: str | None, parts: int = 2) -> tuple[int, ...]:
    found = re.search(r"\.".join([r"(\d+)"] * parts), text or "")
    return tuple(int(p) for p in found.groups()) if found else ()


def _dotted(version: tuple[int, ...]) -> str:
    return ".".join(map(str, version))


def _ghostty_linux(path: str | None) -> Check:
    if path is None:
        return Check(FAIL, "ghostty", "not found")
    version = _version(_run(["ghostty", "+version"]))
    if not version:
        return Check(WARN, "ghostty", f"{path}, version unreadable")
    if version < LINUX_MIN_VERSION:
        needed = _dotted(LINUX_MIN_VERSION)
        return Check(
            FAIL, "ghostty", f"{path}, version {_dotted(version)} (needs {needed}+)"
        )
    return Check(OK, "ghostty", f"{path}, version {_dotted(version)}")


def _accessibility(ghostty_on_dbus: bool) -> Check:
    label = "accessibility bus"
    if not ghostty_on_dbus:
        return Check(WARN, label, "not checked: Ghostty is not on D-Bus")
    from cc_tty.terminals.ghostty import a11y
    from cc_tty.terminals.ghostty.linux import accessible_windows

    windows = accessible_windows(with_tabs=False)
    if not windows:
        why = a11y.unreachable() if windows is None else None
        return Check(
            WARN,
            label,
            "Ghostty's windows unreadable: no tab order, no automatic switch"
            + (f"; {why}" if why else ""),
        )
    return Check(OK, label, f"{len(windows)} Ghostty window(s)")


def _linux() -> list[Check]:
    from cc_tty.terminals.ghostty.linux import (
        DBUS_NAME,
        pane_config,
        pane_config_included,
        pane_config_left_set,
    )

    checks = [_ghostty_linux(shutil.which("ghostty"))]
    gdbus = shutil.which("gdbus")
    checks.append(Check(OK if gdbus else FAIL, "gdbus", gdbus or "not found"))
    on_dbus = False
    if gdbus:
        reply = _run(
            [
                "gdbus", "call", "--session", "--dest", "org.freedesktop.DBus",
                "--object-path", "/org/freedesktop/DBus",
                "--method", "org.freedesktop.DBus.NameHasOwner", DBUS_NAME,
            ]
        )  # fmt: skip
        on_dbus = reply == "(true,)"
        detail = DBUS_NAME if on_dbus else f"{DBUS_NAME} not owned"
        checks.append(Check(OK if on_dbus else FAIL, "Ghostty on D-Bus", detail))
    checks.append(_accessibility(on_dbus))
    included = pane_config_included()
    checks.append(
        Check(
            OK if included else WARN,
            "panes (split)",
            "Ghostty includes cc-tty's pane config"
            if included
            else "run `cc-tty setup` once to let split open panes",
        )
    )
    if pane_config_left_set():
        checks.append(
            Check(
                WARN,
                "pane config",
                f"{pane_config()} holds a split's `command` (an interrupted split, "
                "or one under way): run `cc-tty setup`",
            )
        )
    return checks


def _macos() -> list[Check]:
    from cc_tty.terminals.ghostty.macos import APP_PATHS

    checks = []
    app = next((p for p in APP_PATHS if p.exists()), None)
    if app is None:
        return [
            Check(FAIL, "Ghostty.app", "not found in /Applications or ~/Applications")
        ]
    version = _run(
        ["defaults", "read", str(app / "Contents/Info"), "CFBundleShortVersionString"]
    )
    recent = _version(version) >= MACOS_MIN_VERSION
    checks.append(
        Check(
            OK if recent else FAIL,
            "Ghostty.app",
            f"{app}, version {version or '?'}"
            + ("" if recent else " (AppleScript needs 1.3+)"),
        )
    )
    if _run(["pgrep", "-x", "ghostty"]) is None:
        checks.append(Check(WARN, "AppleScript", "Ghostty is not running: not checked"))
        return checks
    # May show macOS's Automation prompt once: that grant is what cc-tty needs.
    reply = _run(["osascript", "-e", 'tell application "Ghostty" to get version'])
    checks.append(
        Check(
            OK if reply else FAIL,
            "AppleScript",
            "Ghostty answers"
            if reply
            else "no answer: allow Automation for your terminal in System Settings "
            "> Privacy & Security, and keep `macos-applescript` enabled",
        )
    )
    return checks


def _inside_terminal() -> Check:
    inside = attention.in_supported_terminal()
    return Check(
        OK if inside else WARN, "inside a supported terminal", "yes" if inside else "no"
    )


def _claude_code(executable: str) -> Check:
    label = "Claude Code"
    version = _version(_run([executable, "--version"]), 3)
    if not version:
        return Check(WARN, label, "version unreadable")
    if version < MIN_CLAUDE_CODE:
        return Check(
            FAIL,
            label,
            f"{_dotted(version)}: the mod needs {_dotted(MIN_CLAUDE_CODE)}+: no band, "
            "no naming, no hand-over",
        )
    return Check(OK, label, _dotted(version))


def _claude() -> list[Check]:
    if not shutil.which("claude"):
        return [Check(FAIL, "claude", "not found")]
    here = claude.executable()
    shell = os.environ.get("SHELL") or "bash"
    login = _run([shell, "-lc", "command -v claude"])
    detail = here
    if login and login != here:
        detail += f" (a login shell finds {login}; new tabs use {here})"
    return [Check(OK, "claude", detail), _claude_code(here)]


def _codex_matches(pattern: object, value: str) -> bool:
    # Do not evaluate user regex with Python. Rust and Python disagree on
    # syntax and semantics. Verify universal, exact and anchored names only.
    if pattern in (None, "", "*", ".*", "^.*$"):
        return True
    if not isinstance(pattern, str):
        return False
    if re.fullmatch(r"[a-zA-Z0-9_|]+", pattern):
        return value in pattern.split("|")
    if pattern.startswith("^") and pattern.endswith("$"):
        inner = pattern[1:-1]
        if inner.startswith("(") and inner.endswith(")"):
            inner = inner[1:-1]
        if re.fullmatch(r"[a-zA-Z0-9_|]+", inner):
            return value in inner.split("|")
    return False


_CODEX_EVENTS = {
    "SessionStart": ("startup", "resume", "fork", "compact", "clear"),
    "SessionEnd": ("other",),
    "UserPromptSubmit": ("",),
    "PermissionRequest": ("",),
    "PostToolUse": ("",),
    "Stop": ("",),
    "Interrupt": ("",),
}


def _plugin_hooks() -> dict[str, Any]:
    cache = codex.home() / "plugins/cache/cc-tty/cc-tty"
    if not cache.is_dir():
        return {}
    raw = _run(["codex", "plugin", "list", "--json"])
    if not raw:
        raise ValueError
    for plugin in json.loads(raw)["installed"]:
        if plugin["pluginId"] == "cc-tty@cc-tty" and plugin["enabled"]:
            version = plugin["version"]
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._+-]*", version):
                raise ValueError
            file = cache / version / ".codex-plugin/hooks.json"
            return cast("dict[str, Any]", json.loads(file.read_text())["hooks"])
    return {}


def _codex() -> list[Check]:
    path = codex.home() / "hooks.json"
    if not shutil.which("codex") and not path.exists():
        return []
    label = "Codex hooks"
    try:
        user = json.loads(path.read_text())["hooks"] if path.exists() else {}
        plugin = _plugin_hooks()
        for source in (user, plugin):
            for groups in source.values():
                for group in groups:
                    for hook in group["hooks"]:
                        if hook.get("timeout") is not None and (
                            type(hook["timeout"]) is not int
                            or not 0 <= hook["timeout"] < 2**64
                        ):
                            raise ValueError("invalid timeout")
        checks = []
        for event, values in _CODEX_EVENTS.items():
            filters = [
                group.get("matcher")
                for source, command in (
                    (user, "cc-tty hook codex"),
                    (plugin, 'python3 "${PLUGIN_ROOT}/scripts/cc-tty" hook codex'),
                )
                for group in source.get(event, [])
                for hook in group["hooks"]
                if hook.get("type") == "command" and hook.get("command") == command
            ]
            counts = [
                sum(_codex_matches(pattern, value) for pattern in filters)
                for value in values
            ]
            # Tool names are open-ended. A universal hook overlaps any
            # literal tool filter. Treat arbitrary regexes as unverified.
            if max(counts) > 1:
                reason = "duplicate registration"
            elif values == ("",) and len(filters) > 1 and counts[0]:
                if any(
                    isinstance(p, str) and re.fullmatch(r"[a-zA-Z0-9_]+", p)
                    for p in filters
                ):
                    reason = "duplicate registration"
                else:
                    reason = "unverified filter overlap"
            elif min(counts) == 0:
                reason = (
                    "unverified filter or command"
                    if user.get(event) or plugin.get(event)
                    else "missing registration"
                )
            else:
                reason = ""
            checks.append(
                Check(
                    WARN if reason else OK,
                    f"Codex hooks {event}",
                    reason or "configured",
                )
            )
        # Keep the lifecycle summary separate from optional activity tracking.
        level = WARN if any(c.status == WARN for c in checks[:2]) else OK
        return [
            Check(
                level,
                label,
                "effective trust unknown, check /hooks and use --no-daemon",
            ),
            *checks,
        ]
    except (OSError, ValueError, TypeError, KeyError, AttributeError, re.error):
        return [Check(WARN, label, "registration and trust unknown, check /hooks")]


def _codex_status_line() -> list[Check]:
    """Whether the status line is left for the user to choose."""
    home = codex.home()
    if codex_setup.parser() or not (home / "plugins/cache/cc-tty/cc-tty").is_dir():
        return []
    try:
        if "status_line_provider" in (home / "config.toml").read_text(errors="replace"):
            return []
    except OSError:
        pass
    return [
        Check(
            WARN,
            "Codex status line",
            "not set by itself on this Python (3.11 or later does): choose cc-tty "
            "with /statusline in Codex",
        )
    ]


def _codex_naming() -> list[Check]:
    """Whether a Codex tab's title shows the name cc-tty gives its conversation."""
    if not shutil.which("codex") or os.getenv("CC_TTY_CODEX_SHELL"):
        return []
    label = "Codex naming"
    if not codex_config.title_shows_name(codex.home(), os.getenv("CODEX_PROFILE")):
        return [
            Check(
                WARN,
                label,
                "tui.terminal_title leaves out the conversation's name, so tabs "
                "cannot show theirs: add thread-name to it in config.toml, or put "
                'eval "$(cc-tty codex-shell)" in your Bash or Zsh startup file',
            )
        ]
    return [Check(OK, label, 'Optional: eval "$(cc-tty codex-shell)" in Bash or Zsh')]


def _accounts(live: list[sessions.Session]) -> list[Check]:
    checks = []
    for config_dir in sessions.known_config_dirs():
        directory = claude.resolve_config_dir(config_dir)
        if not directory.is_dir():
            continue
        email = claude.account_email(config_dir)
        count = sum(1 for s in live if s.config_dir == config_dir)
        checks.append(
            Check(
                OK if email else WARN,
                f"config {directory}",
                f"{email or 'no account'}, {count} running session(s)",
            )
        )
    return checks


def _registry(records: list[registry.SessionRecord]) -> list[Check]:
    if not records:
        return [Check(WARN, "hook records", "none yet: is the plugin installed?")]
    latest = max(r.started_at for r in records)
    when = datetime.fromtimestamp(latest).strftime("%Y-%m-%d %H:%M")
    detail = f"{len(records)} under {registry.sessions_dir()}, last start {when}"
    return [Check(OK, "hook records", detail)]


def _options(records: list[registry.SessionRecord]) -> dict[str, str]:
    """The plugin options the latest session started with."""
    latest = max(records, key=lambda r: r.started_at, default=None)
    return latest.plugin_options if latest else {}


def _auto_switch_on(options: dict[str, str]) -> bool:
    return options.get("auto_switch", attention.SETTING_OFF) != attention.SETTING_OFF


def _idle_time(options: dict[str, str]) -> Check:
    seconds = idle.seconds()
    if seconds is not None:
        return Check(OK, "idle time", f"idle for {seconds:.0f} s")
    if _auto_switch_on(options):
        return Check(
            WARN, "idle time", "unknown: `auto_switch` never fires on this desktop"
        )
    return Check(OK, "idle time", "unknown: only `auto_switch` needs it")


def _running_watcher() -> Check:
    running = files.read_running()
    if running is not None and running.version == __version__:
        return Check(OK, "watcher", f"running, version {running.version}")
    if running is None:
        which, older = "a version that does not tell its own (0.8.0 or before)", True
    else:
        which = f"version {running.version}"
        older = watcher.version_key(running.version) < watcher.version_key(__version__)
    then = (
        "replaced once a session of this version changes state"
        if older
        else "the later one stays"
    )
    return Check(
        WARN, "watcher", f"running, {which}; this cc-tty is {__version__}: {then}"
    )


def _watcher(drawn: list[sessions.Session], watching: bool) -> Check:
    if watching:
        return _running_watcher()
    if not drawn:
        return Check(OK, "watcher", "not running: no session in the terminal")
    return Check(
        WARN,
        "watcher",
        f"not running though {len(drawn)} session(s) run in the terminal: see "
        "`cc-tty waiting log`",
    )


def _mod(drawn: list[sessions.Session], watching: bool) -> Check:
    recorded = [s for s in drawn if registry.get(s.session_id) is not None]
    if not recorded:
        return Check(OK, "mod", "no session of the plugin in the terminal to check")
    states = attention.all_recorded()
    reporting = sum(1 for s in recorded if s.session_id in states)
    # A session that has not changed state since it started has no record yet.
    if reporting == 0 and not watching:
        return Check(
            WARN,
            "mod",
            f"not loaded: Claude Code {_dotted(MIN_CLAUDE_CODE)}+, then "
            "`/reload-plugins`",
        )
    return Check(OK, "mod", f"{reporting} of {len(recorded)} report their state")


def _tabs(live: list[sessions.Session]) -> Check:
    """Whether tab titles lead to sessions: the tab order, the session that has the
    keyboard, the visited mark and the layout `restore` follows all come from it."""
    label = "tabs"
    drawn = [s for s in live if s.in_supported_terminal]
    if not drawn:
        return Check(OK, label, "no session in the terminal to match")
    titles = terminals.backend().layout()
    if not any(titles):
        return Check(WARN, label, "not checked: Ghostty's tabs cannot be read")
    tabs = runs.live("command")
    matched = {sid for window in layout.match(titles, live, tabs) for sid in window}
    missing = [s for s in drawn if s.session_id not in matched]
    detail = f"{len(drawn) - len(missing)} of {len(drawn)} sessions matched a tab"
    if not missing:
        return Check(OK, label, detail)
    named = Counter(s.name for s in live if s.name)
    tab_names = {tab.name for tab in tabs}
    told, clashes = [], False
    for session in missing:
        if not session.name:
            told.append(f"an unnamed session ({session.session_id[:8]})")
        elif named[session.name] > 1:
            clashes = True
            told.append(
                f"'{session.name}' ({named[session.name]} sessions share this name)"
            )
        elif session.name in tab_names:
            clashes = True
            told.append(f"'{session.name}' (a command tab has this name too)")
        else:
            told.append(f"'{session.name}'")
    detail += f"; unmatched: {', '.join(dict.fromkeys(told))}"
    if len(missing) == len(drawn):
        return Check(WARN, label, f"{detail}: no tab order, no automatic switch")
    # Not a problem by itself: on Linux a tab is titled after one of its panes only.
    return Check(WARN if clashes else OK, label, detail)


def _versions(records: list[registry.SessionRecord]) -> Check:
    running = Counter(
        r.plugin_version for r in records if r.plugin_version and r.running
    )
    if not running:
        return Check(
            OK, "versions", f"{__version__}; no running session recorded its plugin's"
        )
    others = sorted((v, n) for v, n in running.items() if v != __version__)
    if not others:
        return Check(OK, "versions", f"{__version__}, as the running sessions' plugin")
    detail = ", ".join(f"{n} session(s) run plugin {v}" for v, n in others)
    return Check(WARN, "versions", f"this cc-tty is {__version__}, {detail}")


def _cli() -> Check:
    """The `cc-tty` on the PATH, installed apart from the plugin: updating one leaves
    the other as it was."""
    path = shutil.which("cc-tty")
    if path is None:
        return Check(OK, "CLI", "not on your PATH: the plugin runs its own")
    found = _version(_run([path, "--version"]), parts=3)
    ours = _version(__version__, parts=3)
    if not found or not ours:
        return Check(WARN, "CLI", f"{path}: version unknown")
    if found == ours:
        return Check(OK, "CLI", f"{path}, version {__version__}, as this one")
    if found < ours:
        fix = "uv tool upgrade cc-tty (or pipx upgrade cc-tty)"
    else:
        fix = "claude plugin update cc-tty@cc-tty"
    return Check(
        WARN,
        "CLI",
        f"{path} is version {_dotted(found)}, this one {__version__}: {fix}",
    )


def checks() -> list[Check]:
    platform = _macos() if sys.platform == "darwin" else _linux()
    live = [s for s in sessions.live() if s.agent == "claude"]
    records = [r for r in registry.all_records() if r.agent == "claude"]
    options = _options(records)
    drawn = [s for s in live if s.in_supported_terminal]
    watching = lock.is_watching()
    return [
        *platform,
        _inside_terminal(),
        *_claude(),
        *_codex(),
        *_codex_status_line(),
        *_codex_naming(),
        *_accounts(live),
        *_registry(records),
        _idle_time(options),
        _watcher(drawn, watching),
        _mod(drawn, watching),
        _tabs(live),
        _versions(records),
        _cli(),
    ]


def run(args: argparse.Namespace) -> int:
    found = checks()
    width = max(len(c.label) for c in found)
    for c in found:
        line = f"[{c.status:<4}] {c.label:<{width}}  {c.detail}"
        print(line if args.full else redact.text(line))
    return 1 if any(c.status == FAIL for c in found) else 0
