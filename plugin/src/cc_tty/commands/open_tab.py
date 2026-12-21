from __future__ import annotations

import argparse
import os
import shlex
import sys
import time
from collections.abc import Iterator, Sequence
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from cc_tty import (
    agents,
    delegate,
    locks,
    names,
    naming,
    registry,
    runs,
    sessions,
    terminals,
)

TAB_START_TIMEOUT = 15.0
# Under the mod's 60 s limit on a cc-tty command, above a split's own lock.
OPENING_LOCK_TIMEOUT = 45.0


def codex_tab(
    directory: Path,
    name: str | None,
    prompt: str | None,
    save: bool,
    shared: bool = False,
) -> runs.RunRecord:
    if prompt and "\x00" in prompt:
        raise PlanError("a Codex prompt cannot contain NUL")
    home = os.environ.get("CODEX_HOME") or str(Path.home() / ".codex")
    return runs.create(
        "codex",
        directory,
        shlex.join(agents.launch("codex", shared=shared)),
        name,
        config_dir=str(Path(home).absolute()),
        save=save,
        prompt=prompt,
    )


def new_tab_record(args: argparse.Namespace) -> runs.RunRecord | None:
    """The record of the tab or pane to open: a new Claude session, or `--run`."""
    directory = Path(args.directory).expanduser().resolve()
    if not directory.is_dir():
        print(f"cc-tty: {directory} is not a directory", file=sys.stderr)
        return None
    # A dry run records nothing: no tab will run it.
    save = not args.dry_run
    agent = getattr(args, "agent", None)
    handed_over_by = getattr(args, "handed_over_by", None)
    parent_in_name = getattr(args, "parent_in_name", False)
    if parent_in_name and not handed_over_by:
        raise PlanError("--parent-in-name requires --handed-over-by")
    if agent and args.run is not None:
        raise PlanError("--agent and --run exclude each other")
    if args.run:
        return runs.create(
            "command",
            directory,
            args.run,
            args.name,
            save=save,
            account=delegate.pinned_account(directory),
        )
    live = sessions.live()
    name = runs.clean_name(args.name or "") or delegate.session_name_for(
        directory, handed_over_by if parent_in_name else None, live
    )
    if agent == "codex":
        if handed_over_by is not None:
            raise PlanError("--handed-over-by requires Claude Code")
        return codex_tab(directory, name, args.prompt, save)
    parent = delegate.opener(live, handed_over_by)
    remote_control = parent is not None and parent.remote_control
    return runs.create(
        "claude",
        directory,
        delegate.claude_command(directory, name, remote_control),
        name,
        save=save,
        handed_over_by=handed_over_by,
        prompt=args.prompt,
    )


def describe(record: runs.RunRecord) -> str:
    if record.kind == "codex":
        return f"Codex '{record.name}' in {record.cwd}"
    what = "Claude" if record.kind == "claude" else f"`{record.command}`"
    return f"{what} '{record.name}' in {record.cwd}"


@contextmanager
def opening_lock() -> Iterator[None]:
    """One tab, and its pane, at a time: a tab opened meanwhile would take the
    focus the pane's split relies on."""
    try:
        with locks.exclusive(
            registry.state_dir() / "open-tab.lock", OPENING_LOCK_TIMEOUT
        ):
            yield
    except locks.Held:
        raise terminals.Error(
            f"another tab is still opening after {OPENING_LOCK_TIMEOUT:g} s"
        ) from None


def _started(record: runs.RunRecord) -> runs.RunRecord | None:
    """The record once its tab's launcher has recorded itself."""
    deadline = time.monotonic() + TAB_START_TIMEOUT
    while time.monotonic() < deadline:
        current = record.reload()
        if current.pid is not None:
            return current
        time.sleep(0.1)
    return None


Direction = terminals.SplitDirection


BESIDE_TAB, BESIDE_PREVIOUS = "tab", "previous"


class PlanError(Exception):
    pass


@dataclass
class PaneSpec:
    """A pane as asked: what it runs, and optionally its name, its direction and
    which terminal it splits (`tab`, `previous`, or an earlier pane's name)."""

    command: str
    name: str | None = None
    direction: Direction | None = None
    beside: str | None = None


@dataclass
class PanePlan:
    record: runs.RunRecord
    direction: Direction
    beside: str


@dataclass
class TabPlan:
    """A tab to open, and the panes to open in it in turn."""

    tab: runs.RunRecord
    panes: list[PanePlan]

    @property
    def records(self) -> list[runs.RunRecord]:
        return [self.tab, *(pane.record for pane in self.panes)]


def plan_panes(
    specs: Sequence[PaneSpec], cwd: str | Path, save: bool
) -> list[PanePlan]:
    """Checks the panes, then records them. A pane with no direction or no
    `beside` takes the previous pane's (`right` and `previous` for the first); one
    with no name is named after its command (a name is how `focus` and `close`, and
    a later pane's `beside`, find it)."""
    resolved = []
    names: list[str] = []
    direction: Direction = "right"
    beside = BESIDE_PREVIOUS
    for i, spec in enumerate(specs, 1):
        name = spec.name or runs.default_name(spec.command)
        if name in (BESIDE_TAB, BESIDE_PREVIOUS):
            raise PlanError(f"pane {i}: `{name}` is reserved, name the pane otherwise")
        direction = spec.direction or direction
        beside = spec.beside or beside
        if beside not in (BESIDE_TAB, BESIDE_PREVIOUS, *names):
            raise PlanError(
                f"pane {i}: beside {beside!r}: neither `tab`, `previous` nor an "
                "earlier pane of this tab"
            )
        names.append(name)
        resolved.append((spec.command, name, direction, beside))
    return [
        PanePlan(
            runs.create(
                "command",
                cwd,
                command,
                name,
                save=save,
                account=delegate.pinned_account(Path(cwd)),
            ),
            side,
            at,
        )
        for command, name, side, at in resolved
    ]


def pane_specs(args: argparse.Namespace) -> list[PaneSpec]:
    """The panes of the command line: each --pane-* option goes with the
    --pane-run before it."""
    specs: list[PaneSpec] = []
    fields = {
        "pane_name": "name",
        "pane_direction": "direction",
        "pane_beside": "beside",
    }
    for dest, value in args.pane_options:
        flag = "--" + dest.replace("_", "-")
        if dest == "pane_run":
            specs.append(PaneSpec(value))
        elif not specs:
            raise PlanError(f"{flag} before any --pane-run")
        elif getattr(specs[-1], fields[dest]) is not None:
            raise PlanError(f"{flag} given twice for the pane `{specs[-1].command}`")
        else:
            setattr(specs[-1], fields[dest], value)
    return specs


def _open_pane(
    terminal: terminals.Backend,
    beside: runs.RunRecord,
    pane: runs.RunRecord,
    direction: Direction,
) -> bool:
    started = _started(beside)
    if started is None:
        print(f"cc-tty: '{beside.name}' did not start", file=sys.stderr)
        return False
    target = terminals.Beside(started.terminal_id, started.name)
    try:
        terminal.split(runs.tab_command(pane), direction, target)
    except terminals.Error as error:
        print(f"cc-tty: {error}.", file=sys.stderr)
        return False
    return True


def open_planned(
    terminal: terminals.Backend, plan: TabPlan, target: terminals.Target
) -> bool:
    """Opens the tab, then each pane once the terminal it goes beside has started;
    on failure, the panes left unopened are marked closed. Raises `terminals.Error`
    when the tab itself does not open."""
    terminal.open_tabs([runs.tab_command(plan.tab)], target)
    where = "window" if target == "new-window" else "tab"
    print(f"Opened a {where} running {describe(plan.tab)}.")
    opened: dict[str, runs.RunRecord] = {}
    previous = plan.tab
    for i, pane in enumerate(plan.panes):
        beside = {BESIDE_TAB: plan.tab, BESIDE_PREVIOUS: previous}.get(pane.beside)
        beside = beside or opened[pane.beside]
        if not _open_pane(terminal, beside, pane.record, pane.direction):
            for left_out in plan.panes[i:]:
                runs.mark_closed(left_out.record)
            return False
        print(
            f"Opened a pane ({pane.direction} of '{beside.name}') running "
            f"{describe(pane.record)}."
        )
        opened[pane.record.name] = previous = pane.record
    if len(plan.panes) > 1:
        # The panes are open: their sizes are not worth failing for.
        with suppress(terminals.Error):
            terminal.equalize_splits(terminals.Beside(None, plan.tab.name))
    return True


def print_plans(plans: list[TabPlan]) -> None:
    for plan in plans:
        for record in plan.records:
            line = record.command_line
            if record.kind == "codex":
                print(
                    "# app-server: thread/start, thread/name/set "
                    + shlex.quote(record.name)
                )
                line = (
                    record.command
                    + " "
                    + shlex.join(["-c", naming.TITLE, "resume", "<UUID>"])
                )
                if record.prompt:
                    line += " -- '[prompt omitted]'"
            print(f"cd {shlex.quote(record.cwd)} && {line}")


def drivable(terminal: terminals.Backend) -> bool:
    """Whether the terminal can be driven from here; says why not on stderr."""
    missing = terminal.missing()
    if missing is not None:
        print(f"cc-tty: the terminal cannot be driven here: {missing}", file=sys.stderr)
    return missing is None


def run(args: argparse.Namespace) -> int:
    with ExitStack() as pending:
        return _run(args, pending)


def _run(args: argparse.Namespace, pending: ExitStack) -> int:
    terminal = terminals.backend()
    if not args.dry_run and not drivable(terminal):
        return 1
    try:
        specs = pane_specs(args)
        plan_panes(specs, ".", save=False)
        with names.allocation_lock():
            record = new_tab_record(args)
            if record and not args.dry_run:
                pending.enter_context(runs.hold_names([record]))
    except (PlanError, OSError) as error:
        print(f"cc-tty: {error}", file=sys.stderr)
        return 1
    if record is None:
        return 1
    plan = TabPlan(record, plan_panes(specs, record.cwd, save=not args.dry_run))
    if args.dry_run:
        print_plans([plan])
        return 0
    try:
        with opening_lock():
            if not args.window:
                terminal.focus_caller()
            opened = open_planned(
                terminal, plan, "new-window" if args.window else "current-window"
            )
    except terminals.Error as error:
        for left_out in plan.records:
            runs.mark_closed(left_out)
        print(f"cc-tty: {error}.", file=sys.stderr)
        return 1
    return 0 if opened else 1
