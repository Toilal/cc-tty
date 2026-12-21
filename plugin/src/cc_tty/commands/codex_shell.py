"""Opt-in Bash/Zsh wrapper. Let the shell resolve every native invocation."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from cc_tty import delegate, names
from cc_tty.commands import exec_run, open_tab

SCRIPT = """export CC_TTY_CODEX_SHELL=1
function codex {
  if [[ $- == *i* && -t 0 && -t 1 && ${TERM_PROGRAM-} == ghostty &&
        ( $# == 0 || ( $# == 1 && ${1-} == --no-daemon ) ) ]]; then
    command cc-tty codex-shell --launch "$@"
  else
    command codex "$@"
  fi
}"""


def run(args: argparse.Namespace) -> int:
    if not args.launch:
        print(SCRIPT)
        return 0
    try:
        directory = Path.cwd()
        with names.allocation_lock():
            name = delegate.session_name_for(directory)
            tab = open_tab.codex_tab(
                directory, name, None, True, shared=not args.no_daemon
            )
    except OSError as error:
        print(f"cc-tty: {error}", file=sys.stderr)
        return 1
    return exec_run.run(argparse.Namespace(run_id=tab.run_id, direct=True))
