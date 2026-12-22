"""The places a command line writes or may change, read by `cc_tty.bash_targets` from
the cases of `tests/fixtures/bash-targets.ts`, which the mod's `bash-targets.ts` is
tested against too: the two give the same answers."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from cc_tty.bash_targets import Places, bash_places
from cc_tty.shell import lex

FIXTURE = Path(__file__).parent / "fixtures" / "bash-targets.ts"


def _cases() -> Any:
    source = FIXTURE.read_text(encoding="utf-8")
    return json.loads(source.split("\nexport default", 1)[1])


CASES = _cases()


def _broken(case: dict[str, Any]) -> str:
    text: str = case["text"] * case.get("repeat", 1)
    return str(case.get("prefix", "")) + text


@pytest.mark.parametrize("row", CASES["rows"], ids=repr)
def test_bash_places(row: list[Any]) -> None:
    command, writes, *judged = row
    assert bash_places(command) == Places(writes, judged[0] if judged else [])


@pytest.mark.parametrize("case", CASES["broken"], ids=lambda c: repr(c)[:60])
def test_a_broken_command_line_raises_nothing_and_is_read_within_a_second(
    case: dict[str, Any],
) -> None:
    command = _broken(case)

    started = time.monotonic()
    bash_places(command)
    lex(command, 0, False)

    assert time.monotonic() - started < 1


@pytest.mark.parametrize(
    "case", CASES["nesting"]["cases"], ids=lambda c: f"depth {c['depth']}"
)
def test_substitutions_nested_past_the_limit_are_left_unread(
    case: dict[str, Any],
) -> None:
    n = CASES["nesting"]
    depth = case["depth"]
    command = n["open"] * depth + n["inner"] + n["close"] * depth + n["after"]

    assert bash_places(command).writes == case["targets"]


@pytest.mark.parametrize(
    ("kind", "case"),
    [(kind, c) for kind in ("subshells", "groups") for c in CASES[kind]["cases"]],
    ids=lambda v: v if isinstance(v, str) else f"depth {v['depth']}",
)
def test_commands_nested_past_the_recursion_limit_are_read(
    kind: str, case: dict[str, Any]
) -> None:
    n = CASES[kind]
    depth = case["depth"]
    command = n["open"] * depth + n["inner"] + n["close"] * depth + n["after"]

    assert bash_places(command).writes == case["targets"]
