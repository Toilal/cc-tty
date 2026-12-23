"""`cc-tty` command line.

Every command and its options are declared here, which is cheap; the module that runs
a command (`cc_tty.commands.<name>`) is imported only when that command runs.
"""

from __future__ import annotations

import argparse
import importlib
import sys
from collections.abc import Callable, Sequence
from typing import cast

from cc_tty import __version__

Handler = Callable[[argparse.Namespace], int]


# waiting.roster.ORDERS: kept here, as cli.py imports nothing of the package.
ORDERS = ("tabs", "waiting", "oldest", "newest")

# The `waiting` actions `--help` shows: the others, and the options they alone take,
# are the mod's.
WAITING_ACTIONS = ("status", "pause", "resume", "back", "forward", "log", "reload")


def _add_command(
    sub: argparse._SubParsersAction[argparse.ArgumentParser],
    name: str,
    help: str,
    module: str | None = None,
    *,
    internal: bool = False,
) -> argparse.ArgumentParser:
    """`internal`: a command the plugin runs for itself, left out of the list
    `--help` prints."""
    # `help=argparse.SUPPRESS` still lists a subcommand: only one added without
    # `help` is left out.
    parser = (
        sub.add_parser(name, description=help)
        if internal
        else sub.add_parser(name, help=help, description=help)
    )
    parser.set_defaults(handler=f"cc_tty.commands.{module or name}:run")
    return parser


def _add_session_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("session", help="session name, id or id prefix")


def _add_selection_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "sessions",
        nargs="*",
        metavar="SESSION",
        help="only these sessions: name, id or id prefix, looked for in the whole "
        "--since window (written together, before or after the options)",
    )
    parser.add_argument(
        "--account", help="only sessions whose account email contains this text"
    )
    parser.add_argument(
        "--repo",
        metavar="PATH",
        help="only sessions in this repository (its worktrees included)",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="every interrupted session, not only the last batch interrupted together",
    )
    parser.add_argument(
        "--since",
        type=float,
        default=24.0,
        metavar="HOURS",
        help="look back window (default 24)",
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--scan",
        action="store_true",
        help="find sessions from recently written transcripts instead of hook records",
    )
    source.add_argument(
        "--closed",
        action="store_true",
        help=(
            "the tabs, windows and sessions closed on purpose instead"
            " (the last ones, or --all)"
        ),
    )
    parser.add_argument(
        "--summary",
        action=argparse.BooleanOptionalAction,
        help="where each session stopped: last activity, prompt and reply (default: "
        "on when even the latest stopped working over an hour ago)",
    )
    parser.add_argument(
        "--config-dir",
        action="append",
        default=[],
        help="extra Claude config dir to scan (repeatable, with --scan)",
    )


def _add_tab_content_arguments(parser: argparse.ArgumentParser) -> None:
    what = parser.add_mutually_exclusive_group()
    what.add_argument("--prompt", help="first prompt of the new session")
    what.add_argument(
        "--run",
        metavar="COMMAND",
        help="run this shell command instead of Claude (a dev server, logs…)",
    )
    parser.add_argument(
        "--name",
        help="session or tab name (default: the repository's name, numbered if "
        "taken; with --run, the command)",
    )


class _PaneOption(argparse.Action):
    """Keeps the --pane-* options in command-line order, in `args.pane_options`,
    for each to go with the --pane-run before it."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: object,
        option_string: str | None = None,
    ) -> None:
        options = getattr(namespace, "pane_options", None) or []
        namespace.pane_options = [*options, (self.dest, values)]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cc-tty",
        description="Claude Code sessions across your terminal's tabs and panes.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    codex = _add_command(sub, "codex", "launch Codex with verified Ghostty navigation")
    codex.add_argument(
        "arguments",
        nargs=argparse.REMAINDER,
        help="optional --keys first for band navigation, then Codex options and prompt",
    )
    ps = _add_command(sub, "ps", "list running Claude sessions, with their tab")
    ps.add_argument("--repo", metavar="PATH", help="only sessions in this repository")
    ps.add_argument(
        "--account", help="only sessions whose account email contains this text"
    )
    ps.add_argument("--json", action="store_true")

    focus = _add_command(sub, "focus", "bring a session's tab to the front")
    _add_session_argument(focus)
    focus_id = _add_command(
        sub, "focus-id", "focus one exact session ID", "focus_id", internal=True
    )
    focus_id.add_argument("session")
    focus_id.add_argument("pid", type=int)

    waiting = _add_command(
        sub,
        "waiting",
        "the sessions waiting for you: the band's walks, the automatic switches",
    )
    waiting.add_argument(
        "action",
        nargs="?",
        default="status",
        choices=[
            "status",
            "pause",
            "resume",
            "back",
            "forward",
            "cancel",
            "log",
            "id",
            "where",
            "start",
            "to",
            "reload",
        ],
        metavar="{" + ",".join(WAITING_ACTIONS) + "}",
        help="status (default); pause [DURATION]: 30m, 2h… (1 h by default); resume; "
        "back, forward: along the band's list; log: what the watcher decided lately, "
        "and why; reload: have every session reload a plugin run from a checkout",
    )
    waiting.add_argument(
        "value",
        nargs="?",
        help="pause: how long; back, forward: the session to start from (where the "
        "user stands by default)",
    )
    waiting.add_argument("--order", choices=ORDERS, help=argparse.SUPPRESS)
    waiting.add_argument(
        "--answer",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    waiting.add_argument(
        "--from",
        dest="from_session",
        metavar="SESSION",
        help=argparse.SUPPRESS,
    )
    waiting.add_argument(
        "--full",
        action="store_true",
        help="log: home paths, emails and terminal titles as they are (masked by "
        "default)",
    )
    waiting.add_argument(
        "--pause",
        action="store_true",
        help="back, forward, to: also pause the switches for 10 minutes, or until "
        "`resume` (the band shown all the time walks so)",
    )
    waiting.add_argument("--session", help=argparse.SUPPRESS)
    waiting.add_argument(
        "--auto-switch", choices=["all", "questions", "off"], help=argparse.SUPPRESS
    )
    waiting.add_argument("--delay", type=float, help=argparse.SUPPRESS)
    waiting.add_argument(
        "--hand-over", choices=["ask", "terminal", "here"], help=argparse.SUPPRESS
    )
    waiting.add_argument(
        "--notify", choices=["all", "questions", "off"], help=argparse.SUPPRESS
    )

    _add_command(
        sub,
        "next",
        "bring to the front the tab of the next session waiting for you: a question "
        "or a permission first, then a finished turn",
        "next_waiting",
    )

    close = _add_command(sub, "close", "close a session's tab")
    _add_session_argument(close)
    close.add_argument(
        "--keep-shell",
        action="store_true",
        help="stop the session only, leaving the tab and its shell open",
    )

    open_tab = _add_command(
        sub, "open-tab", "open a tab running a new session", "open_tab"
    )
    open_tab.add_argument(
        "directory", nargs="?", default=".", help="where the session runs (default: .)"
    )
    _add_tab_content_arguments(open_tab)
    open_tab.add_argument(
        "--agent", choices=("claude", "codex"), help="session agent (default: claude)"
    )
    open_tab.add_argument(
        "--window", action="store_true", help="open it in a new window"
    )
    open_tab.add_argument(
        "--handed-over-by",
        metavar="SESSION_ID",
        help="the Claude session handing the task over: the only one the new "
        "session's report_back tool reports to",
    )
    open_tab.add_argument(
        "--parent-in-name",
        action="store_true",
        help="with --handed-over-by, put that session's name before the "
        "repository's in the new one's, when it is on another repository",
    )
    open_tab.set_defaults(pane_options=[])
    panes = open_tab.add_argument_group(
        "panes",
        "Each --pane-run opens one more pane in the new tab, in turn, before the "
        "command returns. The --pane-* options after a --pane-run are that pane's; a "
        "pane without one takes the previous pane's value.",
    )
    panes.add_argument(
        "--pane-run",
        metavar="COMMAND",
        action=_PaneOption,
        help="a pane running this shell command",
    )
    panes.add_argument(
        "--pane-name", action=_PaneOption, help="its name (default: the command)"
    )
    panes.add_argument(
        "--pane-direction",
        choices=["right", "down", "left", "up"],
        action=_PaneOption,
        help="where it opens (default: right)",
    )
    panes.add_argument(
        "--pane-beside",
        metavar="tab|previous|NAME",
        action=_PaneOption,
        help="the terminal it splits: the tab's own (tab), the pane opened before it "
        "(previous) or an earlier pane by name (default: previous)",
    )
    open_tab.add_argument(
        "--dry-run", action="store_true", help="print the command only"
    )

    open_tabs = _add_command(
        sub,
        "open-tabs",
        "open the tabs of a JSON plan, each with its panes, one after another",
        "open_tabs",
    )
    open_tabs.add_argument(
        "--agent",
        choices=("claude", "codex"),
        default="claude",
        help="default agent for session tabs",
    )
    open_tabs.add_argument("plan", help="the plan's JSON file, or - for stdin")
    open_tabs.add_argument(
        "--dry-run", action="store_true", help="print the commands only"
    )

    split = _add_command(
        sub, "split", "split this session's pane, running a new session"
    )
    split.add_argument("direction", choices=["right", "down", "left", "up"])
    split.add_argument(
        "directory", nargs="?", default=".", help="where the session runs (default: .)"
    )
    _add_tab_content_arguments(split)
    split.add_argument("--dry-run", action="store_true", help="print the command only")

    listing = _add_command(sub, "list", "list interrupted sessions", "interrupted")
    _add_selection_arguments(listing)
    listing.add_argument("--json", action="store_true")

    restore = _add_command(sub, "restore", "reopen interrupted sessions as tabs")
    _add_selection_arguments(restore)
    restore.add_argument(
        "--target",
        choices=["new-window", "current-window", "print"],
        help="where the tabs open (default: the current window when it holds only "
        "the tab running this, else one new window per window they were in)",
    )
    restore.add_argument(
        "--dry-run",
        action="store_true",
        help="print the commands without opening anything",
    )

    doctor = _add_command(sub, "doctor", "check the setup cc-tty relies on")
    doctor.add_argument(
        "--full",
        action="store_true",
        help="home paths, emails and terminal titles as they are (masked by default, "
        "for the output to be pasted into an issue)",
    )
    _add_command(
        sub,
        "setup",
        "one-time terminal setup (Ghostty on Linux: lets split open panes)",
    )

    route = _add_command(
        sub, "route", "JSON: a path's repository and its sessions", internal=True
    )
    route.add_argument("path")

    roots = _add_command(
        sub, "roots", "JSON: the repository of each path", internal=True
    )
    roots.add_argument("paths", nargs="+", metavar="path")

    start_turn = _add_command(
        sub,
        "start-turn",
        "give a task to the Codex conversation an open tab shows",
        "start_turn",
        internal=True,
    )
    start_turn.add_argument("session", help="the session's id")
    start_turn.add_argument("--prompt", required=True, metavar="TEXT", help="the task")

    address = _add_command(
        sub,
        "address",
        "JSON: the socket a live session of any Claude account is reached at",
        internal=True,
    )
    address.add_argument("session", help="the session's id")

    _add_command(sub, "statusline", "Codex MCP session band", internal=True)

    hook = _add_command(sub, "hook", "entry point for Claude Code hooks", internal=True)
    hook.add_argument(
        "event", choices=["codex", "session-start", "session-end", "stop"]
    )

    signal = _add_command(
        sub,
        "signal",
        "record whether this session works or waits, ringing its tab (run by the mod)",
        internal=True,
    )
    signal.add_argument("state", choices=["working", "waiting", "done"])
    signal.add_argument("--session", required=True, help="this session's id")
    signal.add_argument("--bell", action="store_true", help="ring the session's tab")
    signal.add_argument(
        "--unless-focused",
        action="store_true",
        help="with --bell, ring only when the session's terminal lacks the keyboard",
    )
    signal.add_argument(
        "--auto-switch",
        choices=["all", "questions", "off"],
        help="the session's auto_switch option",
    )
    signal.add_argument(
        "--delay",
        type=float,
        default=3.0,
        help="seconds the user must be idle in this session before a switch",
    )
    signal.add_argument("--order", choices=ORDERS, help="the band's order option")
    signal.add_argument(
        "--notify",
        choices=["all", "questions", "off"],
        help="the notify option, which the Codex sessions follow too",
    )
    signal.add_argument(
        "--hand-over",
        choices=["ask", "terminal", "here"],
        help="the hand_over option, which the Codex sessions follow too",
    )

    watch = _add_command(
        sub,
        "watch",
        "bring the sessions waiting for you to the front in turn, once you are idle "
        "(started by the mod)",
        internal=True,
    )
    watch.add_argument(
        "--wait",
        type=float,
        default=0.0,
        metavar="SECONDS",
        help="how long to wait for a running watcher to step down (default 0)",
    )

    auto_name = _add_command(
        sub,
        "auto-name",
        "the name this session gets (its repository's), empty if it has one",
        "auto_name",
        internal=True,
    )
    auto_name.add_argument("--directory", help="the session's directory")

    shell = _add_command(
        sub,
        "codex-shell",
        "print the optional Bash/Zsh integration for named Codex sessions",
        "codex_shell",
    )
    shell.add_argument("--launch", action="store_true", help=argparse.SUPPRESS)
    shell.add_argument("--no-daemon", action="store_true", help=argparse.SUPPRESS)
    exec_run = _add_command(
        sub,
        "exec-run",
        "run a tab's recorded command (what tabs run)",
        "exec_run",
        internal=True,
    )
    exec_run.add_argument("run_id")

    _add_command(
        sub,
        "settle",
        "record the tabs closed in a running terminal, after a short delay (run when "
        "a tab ends)",
        internal=True,
    )

    tidy = _add_command(
        sub,
        "tidy",
        "record how the sessions and tabs no hook saw end did (run by the hooks)",
        internal=True,
    )
    tidy.add_argument(
        "--prune", action="store_true", help="drop the records too old to restore"
    )

    snapshot = _add_command(
        sub,
        "snapshot",
        "JSON: record where each session's tab is (run by the hooks)",
        internal=True,
    )
    snapshot.add_argument(
        "--show", action="store_true", help="print the last snapshot, take none"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["codex"] and argv[1:] not in (["-h"], ["--help"]):
        args = build_parser().parse_args(["codex"])
        args.arguments = argv[1:]
    else:
        args = build_parser().parse_args(argv)
    module, _, function = args.handler.partition(":")
    handler = cast("Handler", getattr(importlib.import_module(module), function))
    return handler(args)
