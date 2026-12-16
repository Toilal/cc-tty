"""Every tab or pane cc-tty opens, remembered so a crash loses none and each stays
under control (`ps`, `focus`, `close`, `restore`).

Such a tab runs `cc-tty exec-run <id>`, which records its process, titles the
tab `▶ <name>` and runs the record's command. A Claude tab closes when Claude is
quit; a command's tab, or a Claude one that failed, then becomes a plain shell (a
command's with the command in its history, to run it again). A
record is either:

- `command`: a command of the user's (`open-tab --run`, `split --run`), restarted as
  is by `restore`;
- `codex`: a local Codex session. Its launcher consumes the prompt once.
- `claude`: a Claude session. The launcher follows which session runs in the tab
  (its id changes on `/clear`), so `restore` resumes that conversation, even on an
  account whose Claude Code does not run cc-tty's hooks. Its first prompt, a
  task handed over for one, stays in the record only until that session has taken
  it: until then, `restore` opens the tab again with it.

The end is deliberate when the command (or Claude) exits, Ctrl-C and `/exit`
included, or `cc-tty close` closed it; interrupted when a signal ends the tab
while it runs: Ghostty sends SIGHUP when it closes or crashes. Once Ghostty turns out
to have outlived the tab, the user closed it: `settle_closed_tabs` records so, run
by `settle_later` as the tab ends, and again by the hooks, `list` and `restore`.
A tab whose launcher went with no end recorded (a power loss, SIGKILL) is
interrupted too, and dated once found so (`restore.date_lost`).
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from cc_tty import agents, claude, procs, registry, selfcmd, state

TITLE_PREFIX = "▶ "
EXITED = "exited"
FAILED = "failed"
CHILD_SIGNAL = "child-signal"
INTERRUPTED = "signal"
Kind = Literal["command", "claude", "codex"]
# How long a tab `restore` reopens may take to start: until then, what it brings
# back is no longer to restore.
RESTORE_START_SECONDS = 60.0
_LINE_BREAKS = re.compile(r"[\t\n\v\f\r\x85]+")
# C0 and C1, DEL included.
_CONTROLS = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def runs_dir() -> Path:
    return registry.state_dir() / "runs"


def _path(run_id: str) -> Path:
    return state.record_path(runs_dir(), run_id)


@dataclass
class RunRecord:
    run_id: str
    kind: Kind
    cwd: str
    command: str
    name: str
    created_at: float = field(default_factory=time.time)
    pid: int | None = None
    proc_start: str | None = None
    terminal_id: str | None = None
    terminal_pid: int | None = None
    terminal_start: str | None = None
    session_id: str | None = None
    config_dir: str | None = None
    ended_at: float | None = None
    end_reason: str | None = None
    handed_over_by: str | None = None
    # When its launcher went, for one found gone with no end recorded.
    lost_at: float | None = None
    ambiguous_exit: bool = False
    # When `restore` last reopened its tab.
    restored_at: float | None = None
    # The first prompt of a Claude tab, until its session has taken it.
    prompt: str | None = None
    # The Claude account a command tab runs on (`delegate.pinned_account`): a tab
    # gets the terminal's environment, not that of the session opening it.
    account: str | None = None
    other: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def command_line(self) -> str:
        """What its tab runs: its command, a Claude session's with the first
        prompt it has not taken yet."""
        if self.prompt is None:
            return self.command
        # A prompt starting with a dash is no option to claude after `--`.
        return f"{self.command} -- {shlex.quote(self.prompt)}"

    @property
    def key(self) -> str:
        """Its id in layout snapshots: a Claude tab's is its session's."""
        if self.kind != "command" and self.session_id:
            return self.session_id
        return f"run:{self.run_id}"

    @property
    def tab_open(self) -> bool:
        """Its launcher, or the shell it becomes once the command is over, still
        runs: `execvp` keeps the pid and its start time."""
        return self.pid is not None and procs.is_alive(self.pid, self.proc_start)

    @property
    def running(self) -> bool:
        return self.ended_at is None and self.tab_open

    @property
    def interrupted(self) -> bool:
        if self.end_reason == EXITED or self.end_reason in registry.CLOSED_END_REASONS:
            return False
        if self.kind == "claude" and not self.session_id and self.prompt is None:
            return False
        return self.end_reason == INTERRUPTED or (
            self.pid is not None and not self.running
        )

    @property
    def lost(self) -> bool:
        """Its launcher went with no end recorded."""
        return self.pid is not None and self.ended_at is None and not self.tab_open

    @property
    def awaited(self) -> bool:
        """`restore` reopened its tab a moment ago, and its launcher has not
        started yet."""
        return (
            self.pid is None
            and self.restored_at is not None
            and time.time() - self.restored_at < RESTORE_START_SECONDS
        )

    @property
    def gone_at(self) -> float | None:
        """When it ended, as recorded: by its launcher, else once found gone."""
        return self.ended_at or self.lost_at

    def written_at(self) -> float:
        """Its record's last write: the last sign of a tab that records no end."""
        try:
            return _path(self.run_id).stat().st_mtime
        except OSError:
            return self.created_at

    def interrupted_at(self) -> float:
        return self.gone_at or self.written_at()

    def reopen(self) -> None:
        """As interrupted, not started, until the launcher of the tab `restore`
        opens for it records itself."""
        if self.end_reason is None and self.pid is not None:
            self.ended_at, self.end_reason = self.interrupted_at(), INTERRUPTED
        self.pid = self.proc_start = self.lost_at = None
        # The Ghostty it ran under no longer tells whether its tab was closed.
        self.terminal_pid = self.terminal_start = None
        self.restored_at = time.time()

    def save(self) -> None:
        state.write_json(_path(self.run_id), state.as_data(self), indent=2)

    def reload(self) -> RunRecord:
        return get(self.run_id) or self


def create(
    kind: Kind,
    cwd: str | Path,
    command: str,
    name: str | None = None,
    session_id: str | None = None,
    config_dir: str | None = None,
    save: bool = True,
    handed_over_by: str | None = None,
    prompt: str | None = None,
    account: str | None = None,
) -> RunRecord:
    record = RunRecord(
        run_id=uuid.uuid4().hex[:12],
        kind=kind,
        cwd=str(cwd),
        command=command,
        name=clean_name(name or "") or default_name(command),
        session_id=session_id,
        config_dir=config_dir,
        handed_over_by=handed_over_by,
        prompt=prompt or None,
        account=account,
    )
    if save:
        record.save()
    return record


def clean_name(name: str) -> str:
    """`name` without its control characters, a line break or a tab turned into a
    space: a name is written to the terminal inside the sequence that titles the
    tab, which a control character ends, the rest then read as other sequences."""
    return _CONTROLS.sub("", _LINE_BREAKS.sub(" ", name)).strip()


def default_name(command: str) -> str:
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    return clean_name(" ".join(words[:3]))[:40].strip() or "run"


def _from_data(data: Any, path: Path) -> RunRecord | None:
    if data is None:
        return None
    try:
        record = RunRecord(**state.record_arguments(RunRecord, data))
    except (AttributeError, TypeError) as error:
        state.rejected(path, repr(error))
        return None
    if not state.is_id(record.run_id):
        state.rejected(path, f"not an id: {record.run_id!r}")
        return None
    if (
        record.kind not in ("claude", "command", "codex")
        or data.get("agent", record.kind) != record.kind
    ):
        state.rejected(path, "unknown or inconsistent run agent")
        return None
    if record.kind != "command" and record.session_id is not None:
        try:
            agents.native_id(record.kind, record.session_id)
        except ValueError as error:
            state.rejected(path, str(error))
            return None
    return record


def get(run_id: str) -> RunRecord | None:
    if not state.is_id(run_id):
        return None
    path = _path(run_id)
    return _from_data(state.read_json(path), path)


def update(run_id: str, change: Callable[[RunRecord], bool]) -> RunRecord | None:
    """Apply `change` to the record as it is on disk, under its lock; saved when
    `change` says it changed it. The record afterwards, None when there is none."""
    path = _path(run_id)
    after: list[RunRecord | None] = [None]

    def apply(data: Any) -> Any:
        record = after[0] = _from_data(data, path)
        if record is None or not change(record):
            return None
        return state.as_data(record)

    state.update(path, apply, indent=2)
    return after[0]


def codex_command(tab: RunRecord) -> bool:
    """Before command hooks saved thread IDs, only a direct Codex launch
    can be recognized reliably after its thread moves to another surface.
    Never replay a local TUI's prompt, even if its rollout is lost."""
    if tab.kind != "command":
        return False
    if tab.session_id and tab.session_id.startswith(agents.CODEX_PREFIX):
        return True
    try:
        return any(
            _codex_invocation(shlex.split(part)) for part in _shell_parts(tab.command)
        )
    except ValueError:
        return False


# Preserve quote information until command boundaries are known. With posix
# shlex tokenization the arguments ';' and ; would already be identical.
_SHELL_TOKEN = re.compile(
    r"""\\.|'[^']*'|"(?:\\.|[^"\\])*"|(?<![^\s;&|()])\#[^\n]*"""
    r"""|(?<!<)<<(?P<tabs>-?)(?!<)[ \t]*(?P<delimiter>"""
    r"""(?:\\.|'[^']*'|"(?:\\.|[^"\\])*"|[^\s;&|()\\'"<>])+)"""
    r"""|[;&|()\n]""",
    re.DOTALL,
)


def _shell_parts(command: str) -> list[str]:
    parts = []
    pending = []
    start = pos = 0
    while match := _SHELL_TOKEN.search(command, pos):
        pos = match.end()
        if match["delimiter"]:
            pending.append((shlex.split(match["delimiter"])[0], match["tabs"]))
        elif match[0][0] in ";&|()\n#":
            parts.append(command[start : match.start()].replace("\\\n", ""))
            if match[0] == "\n" and pending:
                # Read bodies in redirection order. Quotes and separators
                # inside them are input data, not shell syntax.
                for delimiter, strip_tabs in pending:
                    while pos < len(command):
                        end = command.find("\n", pos)
                        end = len(command) if end < 0 else end
                        line = command[pos:end]
                        pos = end + 1
                        if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                            break
                pending.clear()
            start = pos
    parts.append(command[start:].replace("\\\n", ""))
    return parts


def _codex_invocation(words: list[str]) -> bool:
    env = False
    i = 0
    while i < len(words):
        word = words[i]
        if re.match(r"^\w+=", word) or (env and (word == "-" or "=" in word)):
            i += 1
            continue
        wrapper = Path(word).name
        if wrapper in ("env", "exec"):
            i += 1
            takes_value = {"-a", "--argv0"}
            env = wrapper == "env"
            if env:
                takes_value.update(
                    {"-u", "--unset", "-C", "--chdir", "-P", "-S", "--split-string"}
                )
            while i < len(words) and words[i].startswith("-"):
                flag = words[i]
                i += 1
                if flag == "--":
                    break
                if env:
                    flag = re.sub(r"^-[iv]+(?=[uCSa])", "-", flag)
                    option, sep, attached = flag.partition("=")
                    if option.startswith("--") and len(option) > 3:
                        for long in ("--unset", "--split-string", "--chdir", "--argv0"):
                            if long.startswith(option):
                                flag = long + sep + attached
                                break
                if env and (
                    flag.startswith(("-S", "--split-string="))
                    or flag == "--split-string"
                ):
                    if flag in ("-S", "--split-string"):
                        if i >= len(words):
                            return False
                        value = words[i]
                        i += 1
                    else:
                        value = (
                            flag[2:]
                            if flag.startswith("-S")
                            else flag.partition("=")[2]
                        )
                    # env inserts the new words at this point, including
                    # options, and resumes parsing in the same invocation.
                    value = value.partition(r"\c")[0].replace(r"\_", " ")
                    words[i:i] = shlex.split(value, comments=True)
                    continue
                if flag in takes_value:
                    i += 1
            continue
        if Path(word).name != "codex":
            return False
        args = words[i + 1 :]
        options = args[: args.index("--")] if "--" in args else args
        return not set(options).intersection(
            {"--version", "-V", "--help", "-h"}
        ) and procs._interactive_codex(args)
    return False


def legacy_layout_key(tab: RunRecord, thread: registry.SessionRecord) -> bool:
    """For older launchers, restrict layout aliases to a matching tab lifetime."""
    return bool(
        tab.terminal_id
        and tab.terminal_id == thread.terminal_id
        and tab.terminal_pid
        and tab.terminal_pid == thread.terminal_pid
        and tab.terminal_start
        and tab.terminal_start == thread.terminal_start
        and (tab.restored_at or tab.created_at) <= thread.started_at
        and (tab.ended_at is None or thread.started_at <= tab.ended_at)
    )


def bind_command(tab: RunRecord, key: str) -> None:
    def attach(record: RunRecord) -> bool:
        if record.kind != "command" or record != tab:
            return False
        record.session_id = key
        return True

    update(tab.run_id, attach)


def follow(
    run_id: str, session_id: str, config_dir: str | None, prompt_taken: bool = False
) -> RunRecord | None:
    """Keep a Claude tab's record on the session running in it, until the tab has
    an end, and without its first prompt once `prompt_taken`: that session holds
    it. The record afterwards."""

    def keep_up(record: RunRecord) -> bool:
        now = (session_id, config_dir)
        forgets = prompt_taken and record.prompt is not None
        if record.end_reason is not None or (
            now == (record.session_id, record.config_dir) and not forgets
        ):
            return False
        record.session_id, record.config_dir = now
        if forgets:
            record.prompt = None
        return True

    return update(run_id, keep_up)


def end(run_id: str, reason: str) -> bool:
    """Record that the tab ended now, unless its end is recorded already (`cc-tty
    close` records it before it signals the tab). Whether it recorded it."""
    recorded = False

    def note(record: RunRecord) -> bool:
        nonlocal recorded
        if record.end_reason is not None:
            return False
        if reason == CHILD_SIGNAL:
            record.ambiguous_exit = (
                not record.terminal_pid
                or not record.terminal_start
                or procs.is_alive(record.terminal_pid, record.terminal_start)
            )
        record.ended_at, record.end_reason = time.time(), reason
        recorded = True
        return True

    update(run_id, note)
    return recorded


def note_lost(run_id: str, lost_at: float | None) -> None:
    """When the tab, found gone with no end recorded, went; None for one that turns
    out to run."""

    def lose(record: RunRecord) -> bool:
        if record.ended_at is not None or (record.lost_at is None) == (lost_at is None):
            return False
        if record.kind == "codex":
            record.ambiguous_exit = lost_at is not None and (
                not record.terminal_pid
                or not record.terminal_start
                or procs.is_alive(record.terminal_pid, record.terminal_start)
            )
        record.lost_at = lost_at
        return True

    update(run_id, lose)


def forget_reopening(run_id: str) -> None:
    """Its tab did not open: no longer awaited, unless its launcher started."""

    def forget(record: RunRecord) -> bool:
        if record.pid is not None or record.restored_at is None:
            return False
        record.restored_at = None
        return True

    update(run_id, forget)


def all_records() -> list[RunRecord]:
    records = (get(p.stem) for p in runs_dir().glob("*.json"))
    return [r for r in records if r is not None]


def live(kind: Kind | None = None) -> list[RunRecord]:
    return [r for r in all_records() if r.running and kind in (None, r.kind)]


def find(query: str) -> list[RunRecord]:
    """Open command tabs named `query` (`▶ ` prefix optional) or with that id (`run:`
    prefix optional), those still running their command first."""
    name = query.removeprefix(TITLE_PREFIX.strip()).strip()
    found = [
        r
        for r in all_records()
        if r.kind == "command"
        and r.tab_open
        and (r.name == name or query in (r.run_id, r.key))
    ]
    return [r for r in found if r.running] or found


def mark_closed(record: RunRecord) -> None:
    record.ended_at, record.end_reason = time.time(), registry.CLOSED

    def close(found: RunRecord) -> bool:
        if found.kind == "codex":
            found.prompt = None
        found.ended_at, found.end_reason = record.ended_at, record.end_reason
        return True

    update(record.run_id, close)


def settle_later() -> None:
    """Settle in a process of its own once the delay is over, so a tab closed just
    before Ghostty quits is not taken for one Ghostty took down."""
    subprocess.Popen(
        selfcmd.argv("settle"),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def settle_closed_tabs(min_age: float = registry.SETTLE_DELAY_SECONDS) -> None:
    """Record as closed the sessions and tabs closed in a Ghostty that still runs: it
    outlived them, so it did not crash."""
    registry.settle_closed_tabs(min_age)

    def settle(record: RunRecord) -> bool:
        if record.end_reason != INTERRUPTED or not registry.outlived_by_terminal(
            record.ended_at, record.terminal_pid, record.terminal_start, min_age
        ):
            return False
        record.end_reason = registry.TAB_CLOSED
        return True

    for record in all_records():
        if record.end_reason == INTERRUPTED and registry.outlived_by_terminal(
            record.ended_at, record.terminal_pid, record.terminal_start, min_age
        ):
            update(record.run_id, settle)


# Set for the command a tab cc-tty opened runs: its Claude session is named by
# cc-tty, or resumed, and keeps that name.
RUN_ID_ENV = "CC_TTY_RUN_ID"

# Set for a Claude tab opened for a task another session handed over: the session
# its reports may go to.
HANDED_OVER_BY_ENV = "CC_TTY_HANDED_OVER_BY"


def command_env(record: RunRecord, base: Mapping[str, str]) -> dict[str, str]:
    """The environment of the record's command: `base`, the launcher's, with what
    the record adds."""
    env = {**base, RUN_ID_ENV: record.run_id}
    if record.kind == "codex" and record.config_dir:
        env["CODEX_HOME"] = record.config_dir
    if record.handed_over_by:
        env[HANDED_OVER_BY_ENV] = record.handed_over_by
    if record.account:
        env["CLAUDE_CONFIG_DIR"] = record.account
    elif record.account is not None:
        env.pop("CLAUDE_CONFIG_DIR", None)
        env[claude.RUN_DEFAULT_ENV] = "1"
    return env


# Where the launcher finds the record: a tab does not always get the environment of
# the process that opened it (Ghostty on macOS gives its own).
_STATE_ENV = ("HOME", "XDG_STATE_HOME")


def tab_command(record: RunRecord) -> str:
    """The shell command a tab runs to start (or restart) this record."""
    pinned = [f"{k}={v}" for k in _STATE_ENV if (v := os.environ.get(k))]
    argv = selfcmd.argv("exec-run", record.run_id)
    return shlex.join(["env", *pinned, *argv] if pinned else argv)


def prune(max_age_seconds: float) -> None:
    cutoff = time.time() - max_age_seconds
    state.drop_unreadable(runs_dir(), lambda path: get(path.stem), cutoff)
    for record in all_records():
        # One whose launcher went with no end waits to be dated; one never started
        # has its record's last write only.
        if record.running or (record.lost and record.lost_at is None):
            continue
        if record.interrupted_at() < cutoff:
            _path(record.run_id).unlink(missing_ok=True)
