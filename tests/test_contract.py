"""What the mod and the CLI agree on: the command lines the mod and the plugin's
hooks run, the JSON `route` prints and the watcher's files the mod reads.

Each side is tested against the fixtures of `tests/fixtures/`: here the CLI's parser
and the Python writers, in `tests/mod/` what the mod runs and reads.
"""

from __future__ import annotations

import json
import os
import re
import shlex
from pathlib import Path
from typing import Any

import pytest

from cc_tty import attention, procs, repos, sessions
from cc_tty.cli import build_parser, main
from cc_tty.waiting import files, roster

ROOT = Path(__file__).parent.parent
PLUGIN = ROOT / "plugin"
FIXTURES = ROOT / "tests" / "fixtures"
PLACEHOLDER = re.compile(r"(<[a-z]+>)")


def _fixture(name: str) -> Any:
    """A fixture the mod's tests import: a module whose default export is JSON."""
    source = (FIXTURES / f"{name}.ts").read_text()
    return json.loads(source.split("\nexport default", 1)[1])


FORMS = _fixture("cli-forms")
VALUES: dict[str, str | list[str]] = FORMS["values"]


def _form_id(form: dict[str, Any]) -> str:
    return " ".join(form["argv"])


def _examples(form: dict[str, Any]) -> list[list[str]]:
    """The form's command lines: each value of each of its words once, without and
    with its optional groups."""
    words = [*form["argv"], *(w for group in form.get("optional", []) for w in group)]
    listed = sorted(
        {p for word in words for p in PLACEHOLDER.findall(word)}
        & {p for p, values in VALUES.items() if isinstance(values, list)}
    )

    def filled(word: str, choice: dict[str, str]) -> str:
        def value(found: re.Match[str]) -> str:
            values = VALUES[found.group()]
            return choice.get(found.group()) or (
                values if isinstance(values, str) else values[0]
            )

        return PLACEHOLDER.sub(value, word)

    choices: list[dict[str, str]] = [{}]
    choices += [{p: value} for p in listed for value in VALUES[p][1:]]
    found = []
    for choice in choices:
        argv = [filled(word, choice) for word in form["argv"]]
        optional = [
            filled(word, choice) for group in form.get("optional", []) for word in group
        ]
        found += [argv, argv + optional] if optional else [argv]
        found += [argv + argv[-1:]] if form.get("repeats") else []
    return found


def _stands(word: str, arg: str) -> bool:
    def pattern(part: str) -> str:
        values = VALUES.get(part)
        if values is None:
            return re.escape(part)
        if isinstance(values, str):
            return ".*"
        return "(?:" + "|".join(map(re.escape, values)) + ")"

    return bool(
        re.fullmatch("".join(map(pattern, PLACEHOLDER.split(word))), arg, re.DOTALL)
    )


def _follows(form: dict[str, Any], args: list[str]) -> bool:
    rest = list(args)
    for group in form.get("optional", []):
        for at in range(1, len(rest) - len(group) + 1):
            if all(_stands(w, rest[at + j]) for j, w in enumerate(group)):
                del rest[at : at + len(group)]
                break
    argv = list(form["argv"])
    if form.get("repeats"):
        argv += argv[-1:] * (len(rest) - len(argv))
    return len(rest) == len(argv) and all(
        _stands(word, arg) for word, arg in zip(argv, rest)
    )


@pytest.mark.parametrize("form", FORMS["forms"], ids=_form_id)
def test_every_command_line_the_mod_and_the_hooks_run_parses(
    form: dict[str, Any],
) -> None:
    parser = build_parser()

    for argv in _examples(form):
        assert _follows(form, argv)
        try:
            parsed = parser.parse_args(argv)
        except SystemExit:
            pytest.fail(f"cc-tty {' '.join(argv)}: refused by the parser")
        assert parsed.handler.startswith("cc_tty.commands.")


def test_a_command_line_the_parser_refuses_fails_the_check() -> None:
    renamed = {"argv": ["waiting", "to", "<session>", "--origin", "<session>"]}

    with pytest.raises(pytest.fail.Exception, match="--origin"):
        test_every_command_line_the_mod_and_the_hooks_run_parses(renamed)


def test_the_commands_of_the_plugin_s_hooks_are_among_the_forms() -> None:
    hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text())["hooks"]
    commands = [
        hook["command"]
        for entries in hooks.values()
        for entry in entries
        for hook in entry["hooks"]
    ]

    assert len(commands) == 3
    for command in commands:
        python, script, *args = shlex.split(command)
        assert (python, script) == (
            "python3",
            "${CLAUDE_PLUGIN_ROOT}/scripts/cc-tty",
        )
        assert any(_follows(form, args) for form in FORMS["forms"]), command


def _shape(value: Any) -> Any:
    """What a JSON value is made of: its keys and the kind of each value, a list
    by the kinds of its items."""
    if isinstance(value, dict):
        return {key: _shape(item) for key, item in value.items()}
    if isinstance(value, list):
        shapes = [_shape(item) for item in value]
        return [shape for i, shape in enumerate(shapes) if shape not in shapes[:i]]
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    return "null" if value is None else "string"


def test_route_prints_what_the_mod_s_tests_answer_for_it(
    monkeypatch: pytest.MonkeyPatch,
    isolated_home: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = isolated_home / "api"
    (repo / ".git").mkdir(parents=True)
    config = isolated_home / "account"
    (config / "sessions").mkdir(parents=True)
    (config / ".claude.json").write_text(
        json.dumps({"oauthAccount": {"emailAddress": "user@example.com"}})
    )
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    pid = os.getpid()
    entry = {
        "pid": pid,
        "sessionId": "api-id",
        "cwd": str(repo),
        "procStart": procs.proc_start(pid),
        "kind": "interactive",
        "name": "api",
        "startedAt": 990_500,
    }
    (config / "sessions" / f"{pid}.json").write_text(json.dumps(entry))
    monkeypatch.setattr(procs, "find_claude_pid", lambda: None)
    environ = {"GHOSTTY_SURFACE_ID": "0x1", "TERM_PROGRAM": "ghostty"}
    monkeypatch.setattr(procs, "environ_var", lambda pid, name: environ.get(name))

    assert main(["route", str(repo / "src")]) == 0

    printed = json.loads(capsys.readouterr().out)
    assert [s["session_id"] for s in printed["sessions"]] == ["api-id"]
    assert _shape(printed) == _shape(_fixture("route"))


def test_roots_prints_the_repository_of_each_path_in_turn(
    monkeypatch: pytest.MonkeyPatch,
    isolated_home: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for name in ("api", "scratch/clone"):
        (isolated_home / name / ".git").mkdir(parents=True)
    monkeypatch.setattr(repos, "temp_dirs", lambda: [isolated_home / "scratch"])
    paths = ["api/src/a.py", "loose", "scratch/clone", "api", "x" * 5000]

    assert main(["roots", *(str(isolated_home / p) for p in paths)]) == 0

    api = {"root": str(isolated_home / "api"), "temporary": False}
    none = {"root": None, "temporary": False}
    clone = {"root": str(isolated_home / "scratch/clone"), "temporary": True}
    assert json.loads(capsys.readouterr().out) == [api, none, clone, api, none]


def _session(name: str) -> sessions.Session:
    return sessions.Session(
        session_id=f"{name}-id",
        pid=1,
        cwd="/work/api",
        name=name,
        account=None,
        config_dir=None,
        repo=None,
        terminal_id="1a",
        in_supported_terminal=True,
    )


def _written(name: str) -> Any:
    return json.loads((files.state_dir() / name).read_text())


def test_the_watcher_s_files_are_written_as_the_mod_s_tests_read_them() -> None:
    expected = _fixture("waiting")
    live = [_session(name) for name in ("api", "web", "docs")]
    states = {
        "api-id": attention.Attention(attention.WORKING, at=900.5),
        "web-id": attention.Attention(attention.DONE, at=950.5, served=True),
        "docs-id": attention.Attention(attention.WAITING, at=980.5),
    }
    listed = roster.roster(live, states, roster.TABS, {"api-id": 0, "web-id": 1})
    queued = {e.session.session_id for e in roster.queue(live, states)}

    roster.write_roster(listed, queued)
    files.write_pending(
        files.Pending("web-id", "docs-id", "docs", attention.WAITING, 999.5, 1004.5)
    )
    files.extend_trail("api-id", "api", "web-id", "web", 990.5)

    for name in ("sessions.json", "pending.json", "trail.json"):
        assert _written(name) == expected[name], name
        assert _shape(_written(name)) == _shape(expected[name]), name


def test_a_file_written_in_another_shape_differs_from_the_fixture() -> None:
    expected = _fixture("waiting")["pending.json"]
    renamed = {("until" if k == "deadline" else k): v for k, v in expected.items()}

    assert _shape(renamed) != _shape(expected)
    assert _shape({**expected, "deadline": "soon"}) != _shape(expected)


def test_a_walk_holds_the_switches_as_long_as_the_mod_s_tests_have_it() -> None:
    assert _fixture("waiting")["by_hand_seconds"] == files.BY_HAND_SECONDS
    source = (PLUGIN / "hooks" / "watcher.ts").read_text()
    assert f"BY_HAND_MS = {files.BY_HAND_SECONDS / 60:g} * 60_000" in source


def test_a_value_starting_with_a_dash_parses_in_one_argument() -> None:
    parsed = build_parser().parse_args(["open-tab", "/p", "--run=--watch", "--name=-x"])

    assert (parsed.run, parsed.name) == ("--watch", "-x")
