"""Open several tabs from a plan, one complete tab (its panes open) after another.

The plan is JSON, a list of tabs or `{"window": true, "tabs": [...]}` (the tabs in a
new window):

    [{"dir": "~/src/api", "name": "api", "prompt": "…" | "run": "…",
      "panes": [{"run": "python3 -m api", "name": "api-server", "direction": "right",
                 "beside": "tab"}]}]

A pane splits `beside` the tab's own terminal (`tab`), the pane opened before it
(`previous`) or an earlier pane by name; a pane with no `direction` or `beside` takes
the previous pane's (`right` and `previous` for the first).
"""

from __future__ import annotations

import argparse
import json
import sys
from contextlib import ExitStack, suppress
from pathlib import Path
from typing import Any, cast, get_args

from cc_tty import delegate, repos, runs, sessions, terminals
from cc_tty.commands.open_tab import (
    PaneSpec,
    PlanError,
    TabPlan,
    codex_tab,
    drivable,
    open_planned,
    opening_lock,
    plan_panes,
    print_plans,
)

TAB_KEYS = {"agent", "dir", "name", "prompt", "run", "panes"}
PANE_KEYS = {"run", "name", "direction", "beside"}


def _text(entry: dict[str, Any], key: str, where: str) -> str | None:
    value = entry.get(key)
    if value is not None and not isinstance(value, str):
        raise PlanError(f"{where}: `{key}` must be a string")
    return value


def _object(value: object, keys: set[str], where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise PlanError(f"{where}: expected an object")
    if unknown := sorted(set(value) - keys):
        raise PlanError(f"{where}: unknown key(s) {', '.join(unknown)}")
    return value


def read_plan(text: str) -> tuple[bool, list[dict[str, Any]]]:
    try:
        data = json.loads(text)
    except ValueError as error:
        raise PlanError(f"not JSON: {error}") from error
    window = False
    if isinstance(data, dict):
        data = _object(data, {"window", "tabs"}, "plan")
        window = bool(data.get("window"))
        data = data.get("tabs")
    if not isinstance(data, list) or not data:
        raise PlanError("expected a non-empty list of tabs")
    return window, data


def build_plans(tabs: list[Any], save: bool, agent: str = "claude") -> list[TabPlan]:
    """Checks the whole plan before recording anything."""
    specs = []
    live = sessions.live()
    taken: list[str | None] = delegate.taken_names(live)
    parent = delegate.opener(live)
    remote_control = parent is not None and parent.remote_control
    for i, raw in enumerate(tabs, 1):
        where = f"tab {i}"
        tab = _object(raw, TAB_KEYS, where)
        directory = Path(_text(tab, "dir", where) or ".").expanduser().resolve()
        if not directory.is_dir():
            raise PlanError(f"{where}: {directory} is not a directory")
        prompt, command = _text(tab, "prompt", where), _text(tab, "run", where)
        selected = tab.get("agent", agent)
        if selected not in ("codex", "claude"):
            raise PlanError(f"{where}: agent must be claude or codex")
        if "agent" in tab and command is not None:
            raise PlanError(f"{where}: agent and run exclude each other")
        if prompt and command:
            raise PlanError(f"{where}: `prompt` and `run` exclude each other")
        name = _text(tab, "name", where)
        if command is None:
            base = runs.clean_name(repos.name_for(directory)) or "session"
            name = runs.clean_name(name or "") or delegate.unique_session_name(
                base, taken
            )
        taken.append(name)
        panes = tab.get("panes") or []
        if not isinstance(panes, list):
            raise PlanError(f"{where}: `panes` must be a list")
        pane_specs = []
        for j, raw_pane in enumerate(panes, 1):
            pane_where = f"{where}, pane {j}"
            pane = _object(raw_pane, PANE_KEYS, pane_where)
            pane_command = _text(pane, "run", pane_where)
            if not pane_command:
                raise PlanError(f"{pane_where}: `run` is required")
            side = _text(pane, "direction", pane_where)
            if side is not None and side not in get_args(terminals.SplitDirection):
                raise PlanError(f"{pane_where}: unknown direction {side!r}")
            pane_specs.append(
                PaneSpec(
                    pane_command,
                    _text(pane, "name", pane_where),
                    cast("terminals.SplitDirection | None", side),
                    _text(pane, "beside", pane_where),
                )
            )
        try:
            plan_panes(pane_specs, directory, save=False)
        except PlanError as error:
            raise PlanError(f"{where}, {error}") from error
        specs.append((directory, name, prompt, command, pane_specs, selected))

    plans = []
    for directory, name, prompt, command, pane_specs, selected in specs:
        if command is not None:
            record = runs.create(
                "command",
                directory,
                command,
                name,
                save=False,
                account=delegate.pinned_account(directory),
            )
        elif selected == "codex":
            record = codex_tab(directory, name, prompt, save=False)
        else:
            claude = delegate.claude_command(directory, name, remote_control)
            record = runs.create(
                "claude", directory, claude, name, save=False, prompt=prompt
            )
        plans.append(TabPlan(record, plan_panes(pane_specs, directory, save=False)))
    if save:
        for plan in plans:
            for record in plan.records:
                record.save()
    return plans


def run(args: argparse.Namespace) -> int:
    with ExitStack() as pending:
        return _run(args, pending)


def _run(args: argparse.Namespace, pending: ExitStack) -> int:
    terminal = terminals.backend()
    if not args.dry_run and not drivable(terminal):
        return 1
    try:
        text = sys.stdin.read() if args.plan == "-" else Path(args.plan).read_text()
        window, tabs = read_plan(text)
        with delegate.allocation_lock():
            plans = build_plans(tabs, save=not args.dry_run, agent=args.agent)
            if not args.dry_run:
                pending.enter_context(runs.hold_names([plan.tab for plan in plans]))
    except (OSError, PlanError) as error:
        print(f"cc-tty: {args.plan}: {error}", file=sys.stderr)
        return 1
    if args.dry_run:
        print_plans(plans)
        return 0
    unopened = 0
    try:
        with opening_lock():
            try:
                # Once: each tab opens after the focused one, the last pane opened.
                if not window:
                    terminal.focus_caller()
                for unopened, plan in enumerate(plans):
                    target: terminals.Target = (
                        "new-window" if window and unopened == 0 else "current-window"
                    )
                    if not open_planned(terminal, plan, target):
                        for left_out in plans[unopened + 1 :]:
                            for record in left_out.records:
                                runs.mark_closed(record)
                        return 1
            finally:
                with suppress(terminals.Error):
                    terminal.focus_caller()
    except terminals.Error as error:
        for left_out in plans[unopened:]:
            for record in left_out.records:
                runs.mark_closed(record)
        print(f"cc-tty: {error}.", file=sys.stderr)
        return 1
    return 0
