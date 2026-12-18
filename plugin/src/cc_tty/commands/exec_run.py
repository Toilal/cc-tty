from __future__ import annotations

import argparse
import os
import shlex
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import FrameType

from cc_tty import (
    agents,
    claude,
    delegate,
    locks,
    naming,
    procs,
    registry,
    runs,
    sessions,
    state,
)

FOLLOW_INTERVAL_SECONDS = 5.0

HISTORY_ENV = "CC_TTY_HISTORY"
ZDOTDIR_ENV = "CC_TTY_ZDOTDIR"
COMMAND_ENV = "CC_TTY_COMMAND"
TITLE_ENV = "CC_TTY_TITLE"

# The login shells that parse a line quoted by `shlex` as sh does.
SH_LIKE_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh"})
# What any other login shell runs: no shell expands inside single quotes, so each
# reads it the same, and sh takes the command line from the environment.
RELAY = f"""exec /bin/sh -c 'line=${COMMAND_ENV}; unset {COMMAND_ENV}; eval "$line"'"""

# The shell a command's tab becomes once the command is over: the user's rc file,
# then the command in the history (Up runs it again) and the tab's title kept, which
# the user's prompt would set: `■ <name>` at the prompt, `▶ <name>` while the command
# runs again, `▶ <its first words>` while another one does. Each hook goes last, after
# the prompt's own title.
BASHRC = r"""[ -f "$HOME/.bashrc" ] && . "$HOME/.bashrc"
__cc_tty_command=${CC_TTY_HISTORY-}
__cc_tty_name=${CC_TTY_TITLE-}
unset CC_TTY_HISTORY CC_TTY_TITLE
# The history is loaded after the rc file: the command joins it at the first prompt.
__cc_tty_history() {
  [ -n "$__cc_tty_command" ] && history -s "$__cc_tty_command"
  PROMPT_COMMAND=${PROMPT_COMMAND/__cc_tty_history;/}
}
PROMPT_COMMAND="__cc_tty_history;${PROMPT_COMMAND-}"
if [ -n "$__cc_tty_name" ]; then
  __cc_tty_running() {
    local words title
    if [ "$1" = "$__cc_tty_command" ]; then
      title=$__cc_tty_name
    else
      read -r -a words <<<"${1%%$'\n'*}"
      title="${words[*]:0:3}"
      title=${title:0:40}
    fi
    printf '\033]2;%s\007' "▶ $title" >&2
  }
  printf -v __cc_tty_stopped '\033]2;%s\007' "■ $__cc_tty_name"
  # PS1 is drawn after PROMPT_COMMAND, its own title with it: ours goes at its end.
  __cc_tty_ps1='\[${__cc_tty_stopped}\]'
  __cc_tty_keep_title() {
    PS1=${PS1%"$__cc_tty_ps1"}$__cc_tty_ps1
    __cc_tty_armed=1
  }
  # The first simple command of a line, the line in the history by then (not yet
  # when PS0 is drawn); PROMPT_COMMAND starting with __cc_tty_disarm, an empty
  # line runs none. The trap's argument gives `$_` back once it has run.
  __cc_tty_disarm() { :; }
  __cc_tty_debug() {
    [ -n "${__cc_tty_armed-}" ] || return 0
    __cc_tty_armed=
    [ "$BASH_COMMAND" = __cc_tty_disarm ] && return 0
    local line
    # `   5  line`: the entry's number, a `*` or a space, then a space.
    line=$(HISTTIMEFORMAT= builtin history 1)
    line=${line#"${line%%[![:space:]]*}"}
    line=${line#"${line%%[![:digit:]]*}"}
    __cc_tty_running "${line:2}"
  }
  PROMPT_COMMAND="__cc_tty_disarm
$PROMPT_COMMAND
__cc_tty_keep_title"
  if declare -F __bp_preexec_invoke_exec >/dev/null; then
    preexec_functions+=(__cc_tty_running)
  elif [ -z "$(trap -p DEBUG)" ]; then
    trap '__cc_tty_debug "$_"' DEBUG
  fi
fi
"""

# zsh reads its rc files from ZDOTDIR: these relay to the user's.
ZSHENV = f"""__cc_tty_zdotdir=$ZDOTDIR
ZDOTDIR=${{{ZDOTDIR_ENV}:-$HOME}}
[[ -f $ZDOTDIR/.zshenv ]] && . $ZDOTDIR/.zshenv
ZDOTDIR=$__cc_tty_zdotdir
"""
ZSHRC = r"""ZDOTDIR=${CC_TTY_ZDOTDIR:-$HOME}
unset CC_TTY_ZDOTDIR __cc_tty_zdotdir
[[ -f $ZDOTDIR/.zshrc ]] && . $ZDOTDIR/.zshrc
autoload -Uz add-zsh-hook
__cc_tty_command=$CC_TTY_HISTORY
__cc_tty_name=$CC_TTY_TITLE
unset CC_TTY_HISTORY CC_TTY_TITLE
__cc_tty_history() {
  [[ -n $__cc_tty_command ]] && print -s -- "$__cc_tty_command"
  add-zsh-hook -d precmd __cc_tty_history
}
add-zsh-hook precmd __cc_tty_history
__cc_tty_title() { print -n -- $'\e]2;'"$1"$'\a' }
# Each moves itself last, past the hooks a prompt adds as it goes.
__cc_tty_stopped() {
  __cc_tty_title "■ $__cc_tty_name"
  add-zsh-hook -d precmd __cc_tty_stopped
  add-zsh-hook precmd __cc_tty_stopped
}
__cc_tty_running() {
  local title
  local -a words
  if [[ $1 == "$__cc_tty_command" ]]; then
    title=$__cc_tty_name
  else
    words=(${=${1%%$'\n'*}})
    title=${${(j: :)words[1,3]}[1,40]}
  fi
  __cc_tty_title "▶ $title"
  add-zsh-hook -d preexec __cc_tty_running
  add-zsh-hook preexec __cc_tty_running
}
if [[ -n $__cc_tty_name ]]; then
  add-zsh-hook precmd __cc_tty_stopped
  add-zsh-hook preexec __cc_tty_running
fi
"""

# fish runs it (`-C`) once its config is read: the title, through its events and
# `fish_title`, whichever runs last.
FISH_INIT = r"""if set -q CC_TTY_TITLE
    set -g __cc_tty_command $CC_TTY_HISTORY
    set -g __cc_tty_name $CC_TTY_TITLE
    set -g __cc_tty_title "■ $__cc_tty_name"
    function __cc_tty_set_title --argument-names title
        set -g __cc_tty_title $title
        printf '\e]2;%s\a' $title
    end
    function __cc_tty_running --on-event fish_preexec
        if test "$argv[1]" = "$__cc_tty_command"
            __cc_tty_set_title "▶ $__cc_tty_name"
        else
            set -l words (string split -n ' ' -- (string split -m1 \n -- "$argv[1]")[1])
            set -l title (string join ' ' -- $words[1..3])
            __cc_tty_set_title "▶ "(string sub -l 40 -- "$title")
        end
    end
    function __cc_tty_stopped --on-event fish_postexec
        __cc_tty_set_title "■ $__cc_tty_name"
    end
    function fish_title
        echo $__cc_tty_title
    end
end
set -e CC_TTY_HISTORY
set -e CC_TTY_TITLE
"""


def _write(path: Path, text: str) -> None:
    if not path.exists() or path.read_text() != text:
        state.write_text(path, text)


def shell_after(
    shell: str, command: str, name: str
) -> tuple[list[str], dict[str, str]]:
    """The interactive shell a command's tab becomes: `command` already in its
    history, Up bringing it back (bash and zsh), and the tab titled after `name`
    (bash, zsh and fish); another shell as is."""
    env = dict(os.environ)
    directory = registry.state_dir() / "shell"
    base = Path(shell).name
    title = {TITLE_ENV: runs.clean_name(name)}
    if base == "bash":
        _write(directory / "bashrc", BASHRC)
        return [shell, "--rcfile", str(directory / "bashrc")], {
            **env,
            HISTORY_ENV: command,
            **title,
        }
    if base == "zsh":
        zdotdir = directory / "zsh"
        _write(zdotdir / ".zshenv", ZSHENV)
        _write(zdotdir / ".zshrc", ZSHRC)
        env[ZDOTDIR_ENV] = env.get("ZDOTDIR", "")
        env["ZDOTDIR"] = str(zdotdir)
        return [shell], {**env, HISTORY_ENV: command, **title}
    if base == "fish":
        return [shell, "-C", FISH_INIT], {**env, HISTORY_ENV: command, **title}
    return [shell], env


def command_argv(shell: str, command: str) -> tuple[list[str], dict[str, str]]:
    """The login shell running `command`, with what it needs in its environment.

    The login shell gives the tab its environment, but `command` is quoted for sh:
    fish, for one, ends a quoted word elsewhere when a backslash stands before a
    quote, and would run part of an argument as commands. A shell that is not
    sh-like gets the line in its environment and hands it to sh.
    """
    if Path(shell).name in SH_LIKE_SHELLS:
        return [shell, "-lc", command], {}
    return [shell, "-lc", RELAY], {COMMAND_ENV: command}


def title_sequence(name: str) -> str:
    """What titles the tab `▶ <name>`, with no control character but its own."""
    return f"\033]2;{runs.TITLE_PREFIX}{runs.clean_name(str(name))}\a"


def _depth_below(pid: int, ancestor: int) -> int | None:
    """How many processes down from `ancestor` `pid` runs, None when it does not
    descend from it."""
    depth = 0
    current: int | None = pid
    while current is not None and current > 1:
        if current == ancestor:
            return depth
        found = procs.info(current)
        current = found.parent if found else None
        depth += 1
    return None


def _claude_session(child_pid: int) -> claude.LiveSession | None:
    """The interactive Claude session running under the tab's shell, if any: the
    nearest to it, the tab's own, when that one runs another `claude` (from Bash,
    a script)."""
    below: list[tuple[int, int, claude.LiveSession]] = []
    with procs.snapshot():
        for live in claude.live_sessions(sessions.known_config_dirs()):
            if not live.interactive:
                continue
            depth = _depth_below(live.pid, child_pid)
            if depth is not None:
                below.append((depth, live.pid, live))
    return min(below, key=lambda found: found[:2])[2] if below else None


def _leave_to_the_command(signum: int, frame: FrameType | None) -> None:
    del signum, frame


def _follow_claude(record: runs.RunRecord, child: subprocess.Popen[bytes]) -> None:
    """Keep the record on the session running in the tab (its id changes on
    `/clear`), and without the tab's first prompt once that session has taken
    it."""
    awaits_prompt = record.prompt is not None
    while child.poll() is None:
        session = _claude_session(child.pid)
        if session is not None:
            followed = runs.follow(
                record.run_id,
                session.session_id,
                session.config_dir,
                awaits_prompt
                and claude.has_taken_a_prompt(session.config_dir, session.session_id),
            )
            if followed is None or followed.end_reason is not None:
                return
            awaits_prompt = followed.prompt is not None
        time.sleep(FOLLOW_INTERVAL_SECONDS)


def _no_run(run_id: str) -> int:
    print(f"cc-tty: no run {run_id}", file=sys.stderr)
    return 1


def run(args: argparse.Namespace) -> int:
    run_id = args.run_id
    initial = runs.get(run_id)
    if initial is None:
        return _no_run(run_id)
    started: list[subprocess.Popen[bytes]] = []

    def interrupted(signum: int, frame: FrameType | None) -> None:
        del frame
        reason = (
            runs.CHILD_SIGNAL
            if initial.kind == "codex" and signum == signal.SIGTERM
            else runs.INTERRUPTED
        )
        if runs.end(run_id, reason):
            runs.settle_later()
        for child in started:
            child.send_signal(signum)
        sys.exit(128 + signum)

    # Before the record says the tab runs: a signal from then on is recorded.
    for signum in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(signum, interrupted)
    # Ctrl-C is for the command, in the same process group. Caught rather than
    # ignored: an ignored signal stays ignored in the command, across exec.
    signal.signal(signal.SIGINT, _leave_to_the_command)
    pid = os.getpid()
    proc_start, terminal = procs.proc_start(pid), procs.terminal_of(pid)

    prompt: str | None = None

    claimed = False

    def started_here(record: runs.RunRecord) -> bool:
        nonlocal prompt, claimed
        if record.kind == "codex":
            if (
                record.pid is not None
                or record.end_reason is not None
                or (not record.session_id and not record.pending_launch())
            ):
                return False
            prompt, record.prompt = record.prompt, None
        claimed = True
        record.pid, record.proc_start = pid, proc_start
        record.terminal_id = os.environ.get("GHOSTTY_SURFACE_ID")
        record.terminal_pid, record.terminal_start = terminal or (None, None)
        record.ended_at = record.end_reason = None
        return True

    if initial.kind == "codex" and not initial.session_id:
        # Keep the expiry check and publication of our PID indivisible
        # to an allocator reusing a late launcher's name.
        try:
            while True:
                try:
                    with delegate.allocation_lock():
                        record = runs.update(run_id, started_here)
                    break
                except locks.Held:
                    pending = runs.get(run_id)
                    if pending is None or not pending.pending_launch():
                        print("cc-tty: Codex launch no longer pending", file=sys.stderr)
                        return 1
        except OSError as error:
            print(f"cc-tty: {error}", file=sys.stderr)
            return 1
    else:
        record = runs.update(run_id, started_here)
    if record is None:
        return _no_run(run_id)

    if not claimed:
        print(
            "cc-tty: this Codex launch has already been used or expired",
            file=sys.stderr,
        )
        return 1
    sys.stdout.write(title_sequence(record.name))
    sys.stdout.flush()
    shell = os.environ.get("SHELL") or "/bin/bash"
    try:
        os.chdir(record.cwd)
    except OSError as error:
        print(f"cc-tty: {error}", file=sys.stderr)
        if record.kind == "codex":
            runs.end(run_id, runs.FAILED)
            return 1

    def failed_launch() -> int:
        runs.end(run_id, runs.FAILED)
        if not getattr(args, "direct", False) and sys.stdin.isatty():
            for signum in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
                signal.signal(signum, signal.SIG_DFL)
            os.execvp(shell, [shell])
        return 1

    thread = None
    if record.kind == "codex":
        argv = shlex.split(record.command)
        if not record.session_id:
            try:
                thread = naming.create(
                    argv[:-1],
                    runs.command_env(record, os.environ),
                    record.cwd,
                    record.name,
                )
                key = agents.reference("codex", thread)
                runs.follow(run_id, key, record.config_dir)
                argv += ["-c", naming.TITLE, "resume", thread]
            except OSError as error:
                print(f"cc-tty: {error}", file=sys.stderr)
                return failed_launch()
        if prompt is not None:
            argv.extend(["--", prompt])
        relayed: dict[str, str] = {}
    else:
        argv, relayed = command_argv(shell, record.command_line)
    try:
        child = subprocess.Popen(
            argv, env={**runs.command_env(record, os.environ), **relayed}
        )
    except OSError as error:
        if record.kind != "codex":
            raise
        print(f"cc-tty: {error}", file=sys.stderr)
        if thread:
            line = naming.recovery(
                shlex.split(record.command)[:-1],
                runs.command_env(record, os.environ),
                thread,
            )
            print(f"Run manually: {line}", file=sys.stderr)
        return failed_launch()
    started.append(child)

    if record.kind == "claude":
        threading.Thread(
            target=_follow_claude, args=(record, child), daemon=True
        ).start()
    code = child.wait()
    reason = runs.EXITED
    if record.kind == "codex" and code:
        reason = runs.CHILD_SIGNAL if code < 0 else runs.FAILED
    runs.end(run_id, reason)
    if getattr(args, "direct", False):
        return code if code >= 0 else 128 - code
    if record.kind != "command" and code == 0:
        # Claude was quit (`/exit`): its tab goes with it.
        return 0
    # Over, nothing left to restore: the tab becomes a plain shell, so a command's
    # output, or Claude's error, can still be read, and the command run again.
    for signum in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, signal.SIG_DFL)
    if record.kind == "command":
        argv, env = shell_after(shell, record.command, record.name)
        os.execvpe(shell, argv, env)
    os.execvp(shell, [shell])
    return 0  # never reached: execvp replaces the process
