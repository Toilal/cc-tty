from __future__ import annotations

import argparse
import contextlib
import json
import sys
import time

from cc_tty import agents, attention, layout, registry, restore, runs, state

RECORD_RETENTION_SECONDS = 14 * 24 * 3600
# A new tab changes the layout: snapshot it sooner than after a turn.
START_SNAPSHOT_INTERVAL = 3.0
# Settling reads every record cc-tty keeps: after a turn, at most this often
# across sessions.
TURN_SETTLE_INTERVAL = 60.0


def _due(name: str, interval: float) -> bool:
    stamp = registry.state_dir() / name
    try:
        if time.time() - stamp.stat().st_mtime < interval:
            return False
    except OSError:
        pass
    state.touch(stamp)
    return True


def _snapshot_soon(interval: float = layout.MIN_INTERVAL_SECONDS) -> None:
    """A snapshot in the background, unless the watcher runs: it takes them itself,
    from the tabs it reads anyway, without starting a process."""
    from cc_tty.waiting import watcher

    if not watcher.is_watching():
        layout.snapshot_soon(interval)


def run(args: argparse.Namespace) -> int:
    # A hook must never break the Claude session: swallow every error.
    try:
        received = (
            time.clock_gettime_ns(time.CLOCK_MONOTONIC)
            if args.event == "codex"
            else None
        )
        hook_input = json.loads(sys.stdin.read() or "{}")
        if args.event == "codex":
            from cc_tty import codex

            event = hook_input.get("hook_event_name")
            if event == "PreToolUse":
                from cc_tty import codex_guard

                reason = codex_guard.denial(hook_input)
                if reason is not None:
                    print(json.dumps(codex_guard.hook_output(reason)))
                return 0
            if event == "UserPromptSubmit":
                from cc_tty import codex_guard

                # Counted apart: what the user writes reaches the guard even when
                # the recording fails.
                with contextlib.suppress(Exception):
                    codex_guard.note_prompt(hook_input)
            codex.record(hook_input, received)
            if event == "SessionStart" and not hook_input.get("agent_id"):
                from cc_tty import codex_setup

                codex_setup.configure()
            if hook_input.get("agent_id"):
                return 0
            if event == "SessionStart":
                _snapshot_soon(START_SNAPSHOT_INTERVAL)
            elif event == "Stop":
                _snapshot_soon()
            return 0
        session_id = hook_input.get("session_id")
        if session_id:
            agents.native_id("claude", session_id)
        if args.event == "session-start":
            registry.record_start(hook_input)
            registry.prune(RECORD_RETENTION_SECONDS)
            runs.prune(RECORD_RETENTION_SECONDS)
            attention.prune(RECORD_RETENTION_SECONDS)
            if registry.is_interactive_session():
                restore.settle()
                _snapshot_soon(START_SNAPSHOT_INTERVAL)
            # Only from the terminal itself: its config is not written for a user who
            # runs Claude elsewhere.
            if attention.in_supported_terminal():
                from cc_tty import terminals

                terminals.backend().setup()
        elif args.event == "session-end":
            ended = registry.record_end(hook_input)
            if session_id:
                attention.forget(session_id)
            if ended is not None and ended.end_reason == registry.SIGNALLED:
                runs.settle_later()
        elif registry.is_interactive_session():
            registry.record_turn(hook_input)
            if _due("settle.stamp", TURN_SETTLE_INTERVAL):
                restore.settle()
            _snapshot_soon()
    except Exception as error:
        if args.event != "codex":
            print(f"cc-tty: {error}", file=sys.stderr)
    return 0
