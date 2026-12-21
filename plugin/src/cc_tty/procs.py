"""Process helpers: `/proc` on Linux, `ps` elsewhere (macOS)."""

from __future__ import annotations

import calendar
import contextlib
import json
import os
import re
import select
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from cc_tty import marker

PROC = Path("/proc")
LINUX = sys.platform.startswith("linux")
# `etime` counts whole seconds, and Claude Code writes its entry once started.
START_TOLERANCE_SECONDS = 10.0


@dataclass(frozen=True)
class ProcInfo:
    parent: int
    comm: str
    start: str
    # Off Linux: when the process started, from its elapsed time, to the second.
    started_at: float | None = field(default=None, compare=False)


def _linux_info(pid: int) -> ProcInfo | None:
    try:
        stat = (PROC / str(pid) / "stat").read_text()
        comm = (PROC / str(pid) / "comm").read_text().strip()
    except OSError:
        return None
    # The command name (field 2) may contain spaces or parentheses:
    # split after its last ')'.
    fields = stat.rsplit(")", 1)[1].split()
    if fields[0] == "Z":  # Dead, though the parent has yet to reap it.
        return None
    return ProcInfo(parent=int(fields[1]), comm=comm, start=fields[19])


def _run_ps(*args: str) -> str | None:
    try:
        done = subprocess.run(
            ["ps", *args],
            capture_output=True,
            text=True,
            timeout=5,
            # A start time (`lstart`) is told in the caller's time zone and
            # language: the same words for one process wherever it is asked.
            env={**os.environ, "LC_ALL": "C", "TZ": "UTC"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = done.stdout.strip()
    return out if done.returncode == 0 and out else None


def _columns(*names: str) -> str:
    return ",".join(f"{name}=" for name in names)


def _ps(pid: int, *columns: str) -> str | None:
    return _run_ps("-ww", "-p", str(pid), "-o", _columns(*columns))


def etime_seconds(value: str) -> int | None:
    """`ps`'s elapsed time, `[[dd-]hh:]mm:ss`, in seconds."""
    days, _, clock = value.rpartition("-")
    parts = clock.split(":")
    if not 2 <= len(parts) <= 3 or (days and len(parts) != 3):
        return None
    if not all(part.isdigit() for part in parts) or (days and not days.isdigit()):
        return None
    seconds = 0
    for part in parts:
        seconds = seconds * 60 + int(part)
    return seconds + int(days or 0) * 86400


# `etime` has no space, `lstart` five words ("Wed Dec  2 11:26:49 2026" under
# LC_ALL=C), and `comm`, last, is the executable's path, its spaces kept.
INFO_COLUMNS = ("ppid", "etime", "lstart", "comm")
INFO_FIELDS = 8
_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = (
    *("Jan", "Feb", "Mar", "Apr", "May", "Jun"),
    *("Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
)


def _in_local_time(start: str) -> str | None:
    """A start time `ps` told in UTC, as it tells it in this process's time zone."""
    words = start.split()
    try:
        clock = [int(part) for part in words[3].split(":")]
        date = (int(words[4]), _MONTHS.index(words[1]) + 1, int(words[2]))
        local = time.localtime(calendar.timegm((*date, *clock)))
    except (IndexError, ValueError, OverflowError, OSError):
        return None
    return (
        f"{_DAYS[local.tm_wday]} {_MONTHS[local.tm_mon - 1]} {local.tm_mday} "
        f"{local.tm_hour:02}:{local.tm_min:02}:{local.tm_sec:02} {local.tm_year}"
    )


def _parse_info(fields: list[str], now: float) -> ProcInfo | None:
    if len(fields) != INFO_FIELDS or not fields[0].isdigit():
        return None
    age = etime_seconds(fields[1])
    return ProcInfo(
        parent=int(fields[0]),
        comm=Path(fields[7]).name,
        start=" ".join(fields[2:7]),
        started_at=None if age is None else now - age,
    )


def _ps_info(pid: int) -> ProcInfo | None:
    line = _ps(pid, *INFO_COLUMNS)
    if line is None:
        return None
    return _parse_info(line.split(None, INFO_FIELDS - 1), time.time())


def _ps_table() -> dict[int, ProcInfo] | None:
    out = _run_ps("-axww", "-o", _columns("pid", *INFO_COLUMNS))
    if out is None:
        return None
    now = time.time()
    table = {}
    for line in out.splitlines():
        fields = line.split(None, INFO_FIELDS)
        found = _parse_info(fields[1:], now)
        if found is not None and fields[0].isdigit():
            table[int(fields[0])] = found
    # `ps` lists itself at least: an empty table is one it failed to read, which
    # must not call every process dead.
    return table or None


class _Snapshot(threading.local):
    active = False
    table: dict[int, ProcInfo] | None = None


_snapshot = _Snapshot()


@contextlib.contextmanager
def snapshot() -> Iterator[None]:
    """Within it, off Linux, `info` answers from one `ps` table of every process,
    taken on entry, a pid missing from it being dead; if `ps` fails, per pid. For
    one poll: liveness answers must not age."""
    if LINUX or _snapshot.active:
        yield
        return
    _snapshot.active, _snapshot.table = True, _ps_table()
    try:
        yield
    finally:
        _snapshot.active, _snapshot.table = False, None


def info(pid: int) -> ProcInfo | None:
    if LINUX:
        return _linux_info(pid)
    if _snapshot.table is not None:
        return _snapshot.table.get(pid)
    return _ps_info(pid)


def proc_start(pid: int) -> str | None:
    """Start time of a process, to tell a live pid from a recycled one."""
    found = info(pid)
    return found.start if found else None


def _linux_image(fd: int) -> tuple[bytes, ...] | None:
    """One kernel snapshot on the original task, including its executable.

    Compare comm, start tick, code and stack addresses, and argument and
    environment boundaries (proc_pid_stat fields 2, 22, 26-28 and 48-51).
    An exec keeps the start tick. A zombie can still have a readable comm.
    """
    try:
        name, _, row = os.pread(fd, 4096, 0).rpartition(b")")
    except OSError:
        return None
    fields = row.split()
    if len(fields) < 49 or fields[0] in (b"Z", b"X") or fields[25] == b"0":
        return None
    return (name, fields[19], *fields[23:26], *fields[45:49])


@contextlib.contextmanager
def watch_process(pid: int) -> Iterator[Callable[[], bool]]:
    """Arm before validating ownership, then check without spawning ps.

    On macOS a ps row can be stale by the time the subprocess returns.
    The kernel reports an exit or exec even if another client reuses
    the PID. Linux opens stat once so that a later process with the
    same PID cannot answer the final poll.
    """
    if sys.platform == "darwin":
        with contextlib.closing(select.kqueue()) as queue:
            event = select.kevent(
                pid,
                filter=select.KQ_FILTER_PROC,
                flags=select.KQ_EV_ADD,
                fflags=select.KQ_NOTE_EXIT | select.KQ_NOTE_EXEC,
            )
            changed = queue.control([event], 1, 0)
            yield lambda: not changed and not queue.control(None, 1, 0)
    else:
        with (PROC / str(pid) / "stat").open("rb", buffering=0) as task:
            fd = task.fileno()
            image = _linux_image(fd)
            yield lambda: image is not None and _linux_image(fd) == image


def is_alive(pid: int, start: str | None) -> bool:
    """Whether `pid` is the process that started at `start`, as `proc_start` told
    it. Off Linux, `start` may be in local time: the versions of cc-tty that
    ask `ps` in their caller's time zone share the state directory."""
    current = proc_start(pid)
    if current is None:
        return False
    if start is None or current == start:
        return True
    return not LINUX and _in_local_time(current) == start


def is_alive_per_claude(
    pid: int, claude_proc_start: str | None, written_at: float
) -> bool:
    """Liveness of a session listed by Claude Code in an entry last written at
    `written_at`. Its `procStart` is the kernel start time on Linux (as
    `proc_start`), not comparable elsewhere: there, a process started after the
    entry was written did not write it, it got the pid of a dead session."""
    if LINUX:
        return is_alive(pid, claude_proc_start)
    found = info(pid)
    return (
        found is not None
        and found.started_at is not None
        and found.started_at <= written_at + START_TOLERANCE_SECONDS
    )


def _linux_boot_time() -> float | None:
    try:
        lines = (PROC / "stat").read_text().splitlines()
    except OSError:
        return None
    for line in lines:
        name, _, value = line.partition(" ")
        if name == "btime" and value.strip().isdigit():
            return float(value)
    return None


def _sysctl_boot_time() -> float | None:
    # `{ sec = 1796551200, usec = 123456 } Sun Dec  6 09:20:00 2026`
    try:
        done = subprocess.run(
            ["sysctl", "-n", "kern.boottime"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    found = re.search(r"\bsec = (\d+)", done.stdout)
    return float(found.group(1)) if done.returncode == 0 and found else None


def boot_time() -> float | None:
    """When the machine booted: nothing started before it still runs. None when
    it cannot be told. A resume from sleep is no boot."""
    return _linux_boot_time() if LINUX else _sysctl_boot_time()


def _parent_pid(pid: int) -> int | None:
    found = info(pid)
    return found.parent if found else None


def _comm(pid: int) -> str:
    found = info(pid)
    return found.comm if found else ""


def find_claude_pid() -> int | None:
    env_pid = os.environ.get("CLAUDE_PID")
    if env_pid and env_pid.isdigit():
        return int(env_pid)
    pid: int | None = os.getppid()
    while pid is not None and pid > 1:
        if _comm(pid) == "claude":
            return pid
        pid = _parent_pid(pid)
    return None


ENVIRONMENTS_KEPT = 256
_environments: dict[tuple[int, str], str] = {}


def _environment(pid: int) -> str | None:
    """`ps -E`'s line for a process: the environment it started with, which never
    changes. Within a snapshot, which tells the process's start for free, it is
    asked once per process (pid and start) and kept."""
    if _snapshot.table is None:
        return _ps_e(pid)
    found = _snapshot.table.get(pid)
    if found is None:
        return None
    key = (pid, found.start)
    line = _environments.get(key)
    if line is None:
        line = _ps_e(pid)
        if line is None:
            return None
        if len(_environments) >= ENVIRONMENTS_KEPT:
            _environments.clear()
        _environments[key] = line
    return line


def _ps_environ_var(pid: int, name: str) -> str | None:
    # macOS `ps -E` appends the environment to the command line: best effort, a
    # value holding spaces is cut at the first one.
    line = _environment(pid)
    if line is None:
        return None
    prefix = f"{name}="
    for word in line.split(" "):
        if word.startswith(prefix):
            return word[len(prefix) :]
    return None


def _ps_e(pid: int) -> str | None:
    """The environment `ps -E` appends to a process's command line, the command line
    cut off: its arguments (a prompt passed to claude) could hold `NAME=value` words."""
    with_environment = _ps_command(pid, "-E")
    command = _ps_command(pid)
    if with_environment is None or command is None:
        return None
    if not with_environment.startswith(command):
        return None
    return with_environment[len(command) :].strip()


def _ps_command(pid: int, *options: str) -> str | None:
    try:
        done = subprocess.run(
            ["ps", *options, "-ww", "-p", str(pid), "-o", "command="],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def environ_var(pid: int, name: str) -> str | None:
    if not LINUX:
        return _ps_environ_var(pid, name)
    try:
        raw = (PROC / str(pid) / "environ").read_bytes()
    except OSError:
        return None
    prefix = f"{name}=".encode()
    for item in raw.split(b"\0"):
        if item.startswith(prefix):
            return item[len(prefix) :].decode(errors="replace")
    return None


def in_supported_terminal(surface_id: str | None, term_program: str | None) -> bool:
    """Whether a process whose environment holds these `GHOSTTY_SURFACE_ID` and
    `TERM_PROGRAM` draws in a Ghostty terminal, which sets both. Another terminal
    started from a Ghostty tab (an editor's, a multiplexer) inherits the surface
    and names itself: the tab is not its own."""
    if term_program:
        return term_program == "ghostty"
    return bool(surface_id)


def commands_ending(text: str) -> list[int]:
    """The user's other processes whose command line ends with `text`."""
    lines: dict[int, str] = {}
    if LINUX:
        for entry in PROC.iterdir():
            if not entry.name.isdigit():
                continue
            try:
                if entry.stat().st_uid != os.getuid():
                    continue
                raw = (entry / "cmdline").read_bytes()
            except OSError:
                continue
            lines[int(entry.name)] = raw.replace(b"\0", b" ").decode(errors="replace")
    else:
        for line in (_run_ps("-xww", "-o", _columns("pid", "command")) or "").split(
            "\n"
        ):
            pid, _, command = line.strip().partition(" ")
            if pid.isdigit():
                lines[int(pid)] = command
    return [
        pid
        for pid, line in lines.items()
        if line.rstrip().endswith(text) and pid != os.getpid()
    ]


def terminal_of(pid: int, terminal: str = "ghostty") -> tuple[int, str] | None:
    """The terminal emulator `pid` runs under: its pid and start time."""
    parent = _parent_pid(pid)
    while parent is not None and parent > 1:
        found = info(parent)
        if found is None:
            return None
        if found.comm.lower() == terminal:
            return parent, found.start
        parent = found.parent
    return None


def tab_processes(pid: int, terminal: str = "ghostty") -> list[int]:
    """Processes between `pid` and its terminal emulator, nearest first.

    Empty when `pid` does not run under `terminal`. The last one is the tab's own
    process: the terminal closes the tab once it exits.
    """
    chain: list[int] = []
    parent = _parent_pid(pid)
    while parent is not None and parent > 1:
        if _comm(parent).lower() == terminal:
            return chain
        chain.append(parent)
        parent = _parent_pid(parent)
    return []


def tty_of(pid: int) -> str | None:
    """The terminal device a process reads and writes (`/dev/pts/N`, `/dev/ttysN`)."""
    if LINUX:
        for fd in (0, 1, 2):
            try:
                target = os.readlink(f"/proc/{pid}/fd/{fd}")
            except OSError:
                continue
            if target.startswith(("/dev/pts/", "/dev/tty")):
                return target
        return None
    name = _ps(pid, "tty")
    if not name or name.strip("?") == "":
        return None
    return name if name.startswith("/dev/") else f"/dev/{name}"


def _darwin_procargs(pid: int) -> bytes:
    """KERN_PROCARGS2 keeps argv boundaries that ps removes."""
    import ctypes

    query = (ctypes.c_int * 3)(1, 49, pid)  # CTL_KERN, KERN_PROCARGS2
    try:
        data = ctypes.create_string_buffer(os.sysconf("SC_ARG_MAX"))
        size = ctypes.c_size_t(len(data))
        if ctypes.CDLL(None).sysctl(query, 3, data, ctypes.byref(size), None, 0) == 0:
            return data.raw[: size.value]
    except (AttributeError, OSError, ValueError):
        pass
    return b""


def _codex_args(pid: int) -> list[str]:
    if not LINUX:
        # argc, executable path padded with NULs, argv, then environment.
        raw = _darwin_procargs(pid)
        argc = int.from_bytes(raw[:4], sys.byteorder)
        args = raw[4:].partition(b"\0")[2].lstrip(b"\0").split(b"\0")
        return (
            [os.fsdecode(arg) for arg in args[1:argc]] if 0 < argc < len(args) else []
        )
    try:
        return (
            (PROC / str(pid) / "cmdline")
            .read_bytes()
            .decode(errors="replace")
            .rstrip("\0")
            .split("\0")[1:]
        )
    except OSError:
        return []


def codex_server() -> str | None:
    """Only providers and hooks launched by the shared Unix app server."""
    parent = _codex_parent()
    if (
        parent
        and (
            parent[2][:3] == ["app-server", "--listen", "unix://"]
            or parent[2][:4]
            == ["app-server", "--remote-control", "--listen", "unix://"]
        )
        and _codex_parent() == parent
    ):
        # Scope turn activity to one daemon lifetime, never a terminal.
        return f"{parent[0]}:{parent[1]}"
    return None


def codex_tui() -> tuple[int, str] | None:
    """The nearest Codex must own the TUI: a client then, that runs its conversation
    itself, whichever option had it do so. A shared server or nested exec
    can inherit the same Ghostty environment without owning its tab."""
    parent = _codex_parent()
    if parent and parent[2] and _interactive_codex(parent[2]):
        return parent[0], parent[1]
    return None


def _codex_parent() -> tuple[int, str, list[str]] | None:
    pid = os.getppid()
    while pid > 1:
        process = info(pid)
        if not process:
            break
        if process.comm == "codex":
            return pid, process.start, _codex_args(pid)
        pid = process.parent
    return None


def has_ancestor(target: int) -> bool:
    pid = os.getppid()
    while pid > 1:
        if pid == target:
            return True
        parent = _parent_pid(pid)
        if not parent:
            break
        pid = parent
    return False


@dataclass(frozen=True)
class CodexCommand:
    """What an interactive Codex was asked, from its native argv."""

    local: bool = False
    remote: str | None = None
    directory: str | None = None
    conversation: str | None = None
    target: str | None = None
    profile: str | None = None
    title: str | None = None
    # Whether it asked for a configuration of its own, which Codex runs on a server of
    # its own unless told which one to use.
    configured: bool = False


# An `--enable` that changes nothing stays on the shared daemon: rare enough.
_CODEX_CONFIGURES = frozenset(
    {
        "-c",
        "--config",
        "-p",
        "--profile",
        "--enable",
        "--disable",
        "--strict-config",
        "--oss",
    }
)
_CODEX_VALUES = frozenset(
    {
        "-c",
        "--config",
        "--enable",
        "--disable",
        "--remote",
        "--remote-auth-token-env",
        "-m",
        "--model",
        "--local-provider",
        "-p",
        "--profile",
        "-s",
        "--sandbox",
        "-C",
        "--cd",
        "--add-dir",
        "-a",
        "--ask-for-approval",
    }
)
_CODEX_SUBCOMMANDS = frozenset(
    {
        "exec",
        "e",
        "review",
        "agents",
        "login",
        "logout",
        "mcp",
        "mcp-server",
        "plugin",
        "app-server",
        "remote-control",
        "doctor",
        "completion",
        "sandbox",
        "debug",
        "apply",
        "a",
        "queue",
        "archive",
        "delete",
        "migrate-rollouts",
        "migrate-nfs-db",
        "unarchive",
        "cloud",
        "exec-server",
        "features",
        "update",
        "help",
    }
)


def _codex_command(args: list[str]) -> CodexCommand | None:
    """None for a subcommand that draws no conversation. Reads native argv, never
    words from a flattened prompt."""
    local = configured = False
    options: dict[str, str] = {}
    conversation = target = title = None
    i = 0
    while i < len(args):
        word = args[i]
        i += 1
        if word == "--":
            break
        name = value = None
        if word in _CODEX_VALUES:
            name, value = word, args[i] if i < len(args) else ""
            i += 1
        elif word.startswith("--") and "=" in word:
            name, _, value = word.partition("=")
        elif word.startswith(("-C", "-p", "-c")):
            name, value = word[:2], word[2:].removeprefix("=")
        if name is not None and value is not None:
            options[name] = value
            key, _, setting = value.partition("=")
            if name in ("-c", "--config") and key.strip() == "tui.terminal_title":
                title = setting
        elif word in ("-i", "--image"):
            while i < len(args) and not args[i].startswith("-"):
                i += 1
        elif word == "--no-daemon":
            local = True
        elif word.startswith("-"):
            configured |= word in _CODEX_CONFIGURES
        elif conversation is None:
            if word in ("resume", "fork"):
                conversation = word
            elif word in _CODEX_SUBCOMMANDS:
                return None
        elif target is None:
            target = word
    return CodexCommand(
        local=local,
        remote=options.get("--remote"),
        directory=options.get("-C") or options.get("--cd"),
        conversation=conversation,
        target=target,
        profile=options.get("-p") or options.get("--profile"),
        title=title,
        configured=configured or not _CODEX_CONFIGURES.isdisjoint(options),
    )


def _interactive_codex(args: list[str], *, shared: bool = False) -> bool:
    command = _codex_command(args)
    if command is None:
        return False
    return not command.local if shared else command.local or command.remote is None


@dataclass(frozen=True)
class CodexClient:
    """An interactive Codex drawing in a tab of a supported terminal."""

    pid: int
    start: str
    started_at: float
    cwd: str
    surface: str | None
    terminal: str | None
    home: str | None
    marked: bool
    command: CodexCommand


def codex_clients() -> list[CodexClient]:
    """The user's interactive Codex processes, however they were started."""
    found = []
    for pid in _own_pids("codex"):
        process = info(pid)
        command = _codex_command(_codex_args(pid))
        if process is None or command is None or not tty_of(pid):
            continue
        surface = environ_var(pid, "GHOSTTY_SURFACE_ID")
        terminal = environ_var(pid, "TERM_PROGRAM")
        cwd = cwd_of(pid)
        if not cwd or not in_supported_terminal(surface, terminal):
            continue
        found.append(
            CodexClient(
                pid=pid,
                start=process.start,
                started_at=_started_at(process),
                cwd=os.path.normpath(Path(cwd, command.directory or "")),
                surface=surface,
                terminal=terminal,
                home=environ_var(pid, "CODEX_HOME"),
                marked=bool(environ_var(pid, "CC_TTY_CLIENT")),
                command=command,
            )
        )
    return sorted(found, key=lambda client: (client.started_at, client.pid))


def _own_pids(comm: str) -> list[int]:
    if not LINUX:
        table = _snapshot.table or _ps_table() or {}
        return [pid for pid, process in table.items() if process.comm == comm]
    pids = []
    for entry in PROC.iterdir():
        if not entry.name.isdigit():
            continue
        with contextlib.suppress(OSError):
            if (
                entry.stat().st_uid == os.getuid()
                and (entry / "comm").read_text().strip() == comm
            ):
                pids.append(int(entry.name))
    return pids


def _started_at(process: ProcInfo) -> float:
    if process.started_at is not None:
        return process.started_at
    # Both count from the boot, sleep included.
    uptime = float((PROC / "uptime").read_text().split()[0])
    return time.time() - uptime + int(process.start) / os.sysconf("SC_CLK_TCK")


def cwd_of(pid: int) -> str | None:
    if LINUX:
        try:
            return os.readlink(PROC / str(pid) / "cwd")
        except OSError:
            return None
    return _darwin_cwd(pid)


def _darwin_cwd(pid: int) -> str | None:
    """PROC_PIDVNODEPATHINFO: `struct vnode_info_path`, the current directory's then
    the root's, each a `vnode_info` of 152 bytes and a path of 1024."""
    import ctypes

    size = 2 * (152 + 1024)
    data = ctypes.create_string_buffer(size)
    try:
        libproc = ctypes.CDLL("/usr/lib/libproc.dylib")
        got = libproc.proc_pidinfo(pid, 9, ctypes.c_uint64(0), data, size)
    except (AttributeError, OSError):
        return None
    if got != size:
        return None
    return os.fsdecode(data.raw[152 : 152 + 1024].partition(b"\0")[0]) or None


def shared_codex_surfaces(directory: Path) -> set[str]:
    """The tabs of the shared daemon's clients working in this directory."""
    surfaces = set()
    for client in codex_clients():
        with contextlib.suppress(OSError):
            if (
                not client.command.local
                and client.surface
                and directory.samefile(client.cwd)
            ):
                surfaces.add(client.surface)
    return surfaces


def shared_client(root: int, token: str) -> tuple[int, str] | None:
    """The native TUI, directly exec'd or run by the npm shim."""
    found = info(root)
    if not found:
        return None
    pid = root
    if found.comm != "codex":
        if LINUX:
            try:
                children = (
                    (PROC / str(root) / "task" / str(root) / "children")
                    .read_text()
                    .split()
                )
            except OSError:
                return None
            candidates = [
                int(child)
                for child in children
                if child.isdigit() and _comm(int(child)) == "codex"
            ]
        else:
            candidates = [
                p
                for p, proc in (_snapshot.table or _ps_table() or {}).items()
                if proc.parent == root and proc.comm == "codex"
            ]
        if len(candidates) != 1:
            return None
        pid = candidates[0]
        found = info(pid)
        if not found or found.parent != root:
            return None
    args = _codex_args(pid)
    if (
        args[:3] != ["--remote", "unix://", "-c"]
        or len(args) < 4
        or not args[3].startswith("tui.status_line=[")
    ):
        return None
    try:
        if marker.decode(json.loads(args[3].partition("=")[2])) != token:
            return None
    except ValueError:
        return None
    if (
        not _interactive_codex(args, shared=True)
        or environ_var(pid, "CC_TTY_CLIENT") != token
    ):
        return None
    return (pid, found.start) if foreground(pid) and info(pid) == found else None


def foreground(pid: int) -> bool:
    # An existing terminal device alone does not distinguish background jobs.
    if LINUX:
        try:
            fields = (PROC / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()
            if fields[2] != fields[5]:
                return False
        except (OSError, IndexError):
            return False
    elif "+" not in (_ps(pid, "stat") or ""):
        return False
    return True
