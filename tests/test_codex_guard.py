"""The Codex `PreToolUse` guard: a call changing another repository is refused, and
Codex told to ask, unless the user settled where that work goes."""

from __future__ import annotations

import io
import json
import re
import subprocess
from pathlib import Path
from typing import Any, ClassVar

import pytest

from cc_tty import attention, codex_guard, delegate, repos
from cc_tty.cli import main

ROOT = Path(__file__).parent.parent
THREAD = "019b0000-0000-7000-8000-000000000001"


@pytest.fixture
def work(tmp_path, monkeypatch):
    """Two repositories, `here` the session's, and the conversation's file."""
    for name in ("here", "other", "third"):
        (tmp_path / "work" / name / ".git").mkdir(parents=True)
    monkeypatch.setattr(repos, "temp_dirs", lambda: [tmp_path / "scratch"])
    monkeypatch.setattr(
        delegate, "route", lambda path: delegate.Route(root=path, sessions=[])
    )
    return tmp_path / "work"


class Reading:
    """The ephemeral Codex request, stubbed: the words it answers, in turn."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *replies: str | None) -> None:
        self.replies = list(replies)
        self.prompts: list[str] = []
        monkeypatch.setattr(codex_guard, "_run_reading", self.run)

    def run(self, prompt: str, model: object) -> str | None:
        self.prompts.append(prompt)
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


def _transcript(path: Path, *messages: str, source: str = "cli") -> Path:
    lines = [{"type": "session_meta", "payload": {"source": source}}]
    lines += [
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": text}],
            },
        }
        for text in messages
    ]
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    return path


def _call(work: Path, command: str, tool: str = "Bash", **extra: Any) -> dict[str, Any]:
    transcript = work.parent / "rollout.jsonl"
    if not transcript.exists():
        _transcript(transcript, "fix the tests")
    return {
        "hook_event_name": "PreToolUse",
        "session_id": THREAD,
        "cwd": str(work / "here"),
        "transcript_path": str(transcript),
        "model": "gpt-test",
        "tool_name": tool,
        "tool_input": {"command": command},
        **extra,
    }


def _user_writes() -> None:
    codex_guard.note_prompt(
        {"session_id": THREAD, "hook_event_name": "UserPromptSubmit"}
    )


def test_a_change_to_another_repository_nothing_settles_is_refused_and_codex_asks(
    work, monkeypatch
):
    reading = Reading(monkeypatch, "unsaid")

    reason = codex_guard.denial(_call(work, f"rm {work}/other/x"))

    assert reason is not None
    assert f"Make no change to {work}/other" in reason
    for choice in (
        "keep working here",
        "keep working here, for every repository",
        "a new Claude tab",
        "a new Codex tab",
    ):
        assert choice in reason
    assert len(reading.prompts) == 1


def test_an_open_tab_on_the_repository_is_offered_first(work, monkeypatch):
    Reading(monkeypatch, "unsaid")
    tab = delegate.sessions.Session(
        "s1", 1, str(work / "other"), "other2", None, None, str(work / "other"), None
    )
    monkeypatch.setattr(
        delegate, "route", lambda path: delegate.Route(root=path, sessions=[tab])
    )

    reason = codex_guard.denial(_call(work, f"rm {work}/other/x"))

    assert reason is not None
    assert "offering the tab open on it, other2; keep working here" in reason


def test_said_everywhere_lets_every_repository_through_read_once_until_the_user_writes(
    work, monkeypatch
):
    reading = Reading(monkeypatch, "everywhere")

    assert codex_guard.denial(_call(work, f"rm {work}/other/x")) is None
    assert codex_guard.denial(_call(work, f"touch {work}/third/y")) is None
    assert len(reading.prompts) == 1

    _user_writes()
    assert codex_guard.denial(_call(work, f"rm {work}/other/x")) is None
    assert len(reading.prompts) == 2


def test_the_question_carries_the_users_messages_and_their_agents_instructions(
    work, monkeypatch
):
    reading = Reading(monkeypatch, "everywhere")
    _transcript(
        work.parent / "rollout.jsonl",
        "<environment_context>\n  <cwd>/x</cwd>",
        "# AGENTS.md instructions for /w\n\nWork on your own.",
        "ne me dérange pas, fais tout seul",
    )

    codex_guard.denial(_call(work, f"rm {work}/other/x"))

    [prompt] = reading.prompts
    assert "User: ne me dérange pas, fais tout seul" in prompt
    assert "AGENTS.md: # AGENTS.md instructions for /w" in prompt
    assert "<environment_context>" not in prompt
    assert f"the repository {work}/other" in prompt


def test_keep_working_here_holds_for_a_repository_until_an_hour_untouched(
    work, monkeypatch
):
    now = [1_000_000.0]
    monkeypatch.setattr(codex_guard.time, "time", lambda: now[0])
    reading = Reading(monkeypatch, "here", "unsaid")

    assert codex_guard.denial(_call(work, f"rm {work}/other/x")) is None
    _user_writes()
    now[0] += 3000
    assert codex_guard.denial(_call(work, f"rm {work}/other/x")) is None
    now[0] += 3000
    assert codex_guard.denial(_call(work, f"rm {work}/other/x")) is None
    assert len(reading.prompts) == 1

    now[0] += codex_guard.KEEP_HERE_SECONDS + 1
    assert codex_guard.denial(_call(work, f"rm {work}/other/x")) is not None
    assert len(reading.prompts) == 2


def test_here_said_of_one_repository_leaves_the_others_asked(work, monkeypatch):
    Reading(monkeypatch, "here", "unsaid")

    assert codex_guard.denial(_call(work, f"rm {work}/other/x")) is None
    assert codex_guard.denial(_call(work, f"rm {work}/third/x")) is not None


def test_every_repository_answered_to_the_question_holds_for_the_conversation(
    work, monkeypatch
):
    reading = Reading(monkeypatch, "unsaid", "everywhere", "unsaid")

    assert codex_guard.denial(_call(work, f"rm {work}/other/x")) is not None
    _user_writes()
    assert codex_guard.denial(_call(work, f"rm {work}/other/x")) is None
    for _ in range(3):
        _user_writes()
        assert codex_guard.denial(_call(work, f"rm {work}/third/x")) is None
    assert len(reading.prompts) == 2


@pytest.mark.parametrize(
    ("word", "command"),
    [("new-tab", "open-tab"), ("codex-tab", "open-tab"), ("open-tab", "open-tab")],
)
def test_a_tab_chosen_has_codex_open_it_and_holds_until_the_user_has_it_done_here(
    work, monkeypatch, word, command
):
    reading = Reading(monkeypatch, word, word, "here")

    reason = codex_guard.denial(_call(work, f"rm {work}/other/x"))
    assert reason is not None
    assert f" {command} {work}/other" in reason
    assert ("--agent codex" in reason) == (word == "codex-tab")
    assert f"make no change to {work}/other" in reason
    assert codex_guard.denial(_call(work, f"rm {work}/other/y")) is not None
    assert len(reading.prompts) == 1

    _user_writes()
    assert codex_guard.denial(_call(work, f"rm {work}/other/y")) is not None
    assert "only what they said since then counts" in reading.prompts[-1]
    _user_writes()
    assert codex_guard.denial(_call(work, f"rm {work}/other/y")) is None

    codex_guard._change(THREAD, lambda v: v["kept_here"].clear())
    _user_writes()
    codex_guard.denial(_call(work, f"rm {work}/other/y"))
    assert "since then counts" not in reading.prompts[-1]


def test_an_open_codex_tab_chosen_is_given_the_task_as_a_turn(work, monkeypatch):
    Reading(monkeypatch, "open-tab")
    tab = delegate.sessions.Session(
        "codex_x", 1, str(work / "other"), "other", None, None, None, None
    )
    tab.agent = "codex"
    monkeypatch.setattr(
        delegate, "route", lambda path: delegate.Route(root=path, sessions=[tab])
    )

    reason = codex_guard.denial(_call(work, f"rm {work}/other/x"))

    assert reason is not None
    assert " start-turn codex_x --prompt=" in reason


def test_a_tab_chosen_takes_back_a_repository_kept_here(work, monkeypatch):
    now = [1_000_000.0]
    monkeypatch.setattr(codex_guard.time, "time", lambda: now[0])
    Reading(monkeypatch, "here", "new-tab")

    assert codex_guard.denial(_call(work, f"rm {work}/other/x")) is None
    codex_guard._change(THREAD, lambda v: v["kept_here"].clear())
    _user_writes()
    assert codex_guard.denial(_call(work, f"rm {work}/other/x")) is not None
    assert codex_guard.denial(_call(work, f"rm {work}/other/x")) is not None


@pytest.mark.parametrize("mode", ["here", "terminal"])
def test_with_hand_over_here_or_outside_a_terminal_nothing_is_refused_nor_read(
    work, monkeypatch, mode
):
    reading = Reading(monkeypatch, "unsaid")
    attention.remember_options("all", "off", 3.0, mode)
    monkeypatch.setattr(attention, "in_supported_terminal", lambda: False)

    assert codex_guard.denial(_call(work, f"rm {work}/other/x")) is None
    assert reading.prompts == []


def test_with_hand_over_terminal_a_session_in_the_terminal_is_guarded(
    work, monkeypatch
):
    Reading(monkeypatch, "unsaid")
    attention.remember_options("all", "off", 3.0, "terminal")
    monkeypatch.setattr(attention, "in_supported_terminal", lambda: True)

    assert codex_guard.denial(_call(work, f"rm {work}/other/x")) is not None


@pytest.mark.parametrize(
    "reply", [None, "", "I think they said here", "maybe", "unchanged"]
)
def test_a_reading_that_fails_or_answers_no_word_asks(work, monkeypatch, reply):
    Reading(monkeypatch, reply)

    reason = codex_guard.denial(_call(work, f"rm {work}/other/x"))

    assert reason is not None
    assert "ask the user" in reason
    assert "could not read" in reason
    assert f"open-tab {work}/other --prompt=" in reason
    assert f"open-tab {work}/other --agent codex --prompt=" in reason
    assert "make the change again" in reason


@pytest.mark.parametrize("reply", [None, "I cannot tell"])
def test_once_asked_after_a_failed_reading_a_failed_reading_lets_the_call_through(
    work, monkeypatch, reply
):
    reading = Reading(monkeypatch, reply)
    call = _call(work, f"rm {work}/other/x")
    assert codex_guard.denial(call) is not None
    assert codex_guard.denial(call) is not None
    assert len(reading.prompts) == 1

    _user_writes()

    assert codex_guard.denial(call) is None
    assert codex_guard.denial(call) is None
    assert len(reading.prompts) == 2


def test_a_failed_reading_lets_through_only_the_repository_it_asked_about(
    work, monkeypatch
):
    Reading(monkeypatch, None)
    assert codex_guard.denial(_call(work, f"rm {work}/other/x")) is not None
    _user_writes()

    assert codex_guard.denial(_call(work, f"rm {work}/third/x")) is not None


def test_a_reading_that_works_again_settles_as_usual(work, monkeypatch):
    Reading(monkeypatch, None, "unsaid", None)
    call = _call(work, f"rm {work}/other/x")
    assert "could not read" in codex_guard.denial(call)
    _user_writes()

    reason = codex_guard.denial(call)
    assert reason is not None
    assert "could not read" not in reason
    _user_writes()

    assert "could not read" in codex_guard.denial(call)


class Process:
    """A `codex exec` stubbed: `write` its reply, or `late` past its time."""

    started: ClassVar[list[Process]] = []

    def __init__(self, argv, write: str | None, late: bool, **kwargs) -> None:
        self.argv, self.write, self.late, self.kwargs = argv, write, late, kwargs
        self.pid = 4242
        self.timeout: float | None = None
        Process.started.append(self)

    def communicate(self, prompt, timeout):
        self.timeout = timeout
        if self.late:
            raise subprocess.TimeoutExpired(self.argv, timeout)
        workdir = Path(self.argv[self.argv.index("-C") + 1])
        assert list(workdir.iterdir()) == []
        if self.write is not None:
            Path(self.argv[self.argv.index("-o") + 1]).write_text(self.write)
        return "", ""

    def wait(self):
        return -9


@pytest.fixture
def codex_exec(monkeypatch):
    monkeypatch.setattr(codex_guard.shutil, "which", lambda name: "/usr/bin/codex")
    Process.started = []

    def start(write: str | None = None, late: bool = False) -> list[Process]:
        monkeypatch.setattr(
            codex_guard.subprocess,
            "Popen",
            lambda argv, **kwargs: Process(argv, write, late, **kwargs),
        )
        return Process.started

    return start


def test_a_reading_past_its_time_is_stopped_with_all_it_started_and_asks(
    work, monkeypatch, codex_exec
):
    started = codex_exec(late=True)
    killed: list[tuple[int, int]] = []
    monkeypatch.setattr(codex_guard.os, "killpg", lambda *a: killed.append(a))

    assert codex_guard.denial(_call(work, f"rm {work}/other/x")) is not None
    [process] = started
    assert process.timeout == codex_guard.READ_TIMEOUT_SECONDS == 15
    assert process.kwargs["start_new_session"] is True
    assert killed == [(4242, codex_guard.signal.SIGKILL)]


def test_the_reading_runs_no_tool_no_hook_no_plugin_and_keeps_no_conversation(
    work, codex_exec
):
    started = codex_exec(write="here\n")

    assert codex_guard.denial(_call(work, f"rm {work}/other/x")) is None
    [argv] = [process.argv for process in started]
    assert argv[:2] == ["/usr/bin/codex", "exec"]
    for flag in ("--ephemeral", "--ignore-user-config", "--skip-git-repo-check"):
        assert flag in argv
    disabled = {argv[i + 1] for i, a in enumerate(argv) if a == "--disable"}
    assert {"hooks", "plugins"} <= disabled
    assert argv[argv.index("-s") + 1] == "read-only"
    assert argv[argv.index("-m") + 1] == "gpt-test"
    assert list(codex_guard._reading_dir().iterdir()) == []


@pytest.mark.parametrize(
    "command",
    [
        "cat {work}/other/x",
        "git -C {work}/other log",
        "rm {work}/here/x",
        "rm {scratch}/clone/x",
    ],
)
def test_a_command_reading_another_repository_or_writing_a_temporary_one_is_let_through(
    work, monkeypatch, command
):
    reading = Reading(monkeypatch, "unsaid")
    scratch = work.parent / "scratch"
    (scratch / "clone" / ".git").mkdir(parents=True)

    call = _call(work, command.format(work=work, scratch=scratch))

    assert codex_guard.denial(call) is None
    assert reading.prompts == []


@pytest.mark.parametrize(
    "extra", [{"agent_id": "a1"}, {"review_only": True}], ids=["subagent", "review"]
)
def test_a_subagents_or_a_reviews_call_is_let_through(work, monkeypatch, extra):
    reading = Reading(monkeypatch, "unsaid")

    assert codex_guard.denial(_call(work, f"rm {work}/other/x", **extra)) is None
    assert reading.prompts == []


def test_a_codex_exec_session_is_let_through(work, monkeypatch):
    reading = Reading(monkeypatch, "unsaid")
    _transcript(work.parent / "rollout.jsonl", "do it", source="exec")

    assert codex_guard.denial(_call(work, f"rm {work}/other/x")) is None
    assert reading.prompts == []


@pytest.mark.parametrize(
    "line",
    [
        "*** Add File: {work}/other/new.py",
        "*** Update File: {work}/other/a.py",
        "*** Delete File: {work}/other/b.py",
        "*** Update File: {work}/here/a.py\n*** Move to: {work}/other/a.py",
        "*** Update File: ../other/a.py",
    ],
)
def test_a_patch_changing_another_repository_is_guarded(work, monkeypatch, line):
    Reading(monkeypatch, "unsaid")
    patch = f"*** Begin Patch\n{line.format(work=work)}\n+x\n*** End Patch\n"

    assert codex_guard.denial(_call(work, patch, tool="apply_patch")) is not None


def test_a_patch_changing_this_repository_alone_is_let_through(work, monkeypatch):
    reading = Reading(monkeypatch, "unsaid")
    patch = f"*** Begin Patch\n*** Update File: {work}/here/a.py\n*** End Patch\n"

    assert codex_guard.denial(_call(work, patch, tool="apply_patch")) is None
    assert reading.prompts == []


def test_a_command_given_as_its_argv_is_read(work, monkeypatch):
    Reading(monkeypatch, "unsaid")
    call = _call(work, "")
    call["tool_input"] = {"command": ["bash", "-lc", f"rm {work}/other/x"]}

    assert codex_guard.denial(call) is not None


def _hook(monkeypatch, capsys, payload: dict[str, Any]) -> str:
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert main(["hook", "codex"]) == 0
    return capsys.readouterr().out


def test_the_hook_prints_codexs_refusal(work, monkeypatch, capsys):
    Reading(monkeypatch, "unsaid")

    out = json.loads(_hook(monkeypatch, capsys, _call(work, f"rm {work}/other/x")))

    decision = out["hookSpecificOutput"]
    assert decision["hookEventName"] == "PreToolUse"
    assert decision["permissionDecision"] == "deny"
    assert "ask the user" in decision["permissionDecisionReason"]


def test_a_failing_guard_lets_the_call_through(work, monkeypatch, capsys):
    def broken(payload):
        raise RuntimeError("boom")

    monkeypatch.setattr(codex_guard, "denial", broken)

    assert _hook(monkeypatch, capsys, _call(work, f"rm {work}/other/x")) == ""


def test_the_users_prompt_through_the_hook_has_the_conversation_read_again(
    work, monkeypatch, capsys
):
    reading = Reading(monkeypatch, "everywhere")
    assert _hook(monkeypatch, capsys, _call(work, f"rm {work}/other/x")) == ""

    _hook(
        monkeypatch,
        capsys,
        {"hook_event_name": "UserPromptSubmit", "session_id": THREAD, "cwd": "/"},
    )
    assert _hook(monkeypatch, capsys, _call(work, f"rm {work}/other/x")) == ""
    assert len(reading.prompts) == 2


def test_the_codex_plugin_runs_the_guard_before_each_tool():
    hooks = json.loads((ROOT / "plugin/.codex-plugin/hooks.json").read_text())["hooks"]

    [entry] = hooks["PreToolUse"]
    assert "matcher" not in entry
    assert entry["hooks"][0]["command"].endswith('/scripts/cc-tty" hook codex')


@pytest.mark.parametrize(
    ("reply", "word"),
    [
        ("here", "here"),
        (" Everywhere.\n", "everywhere"),
        ("`codex-tab`", "codex-tab"),
        ("here and there", None),
        ("tab", None),
        ("", None),
    ],
)
def test_a_reply_is_one_word_alone(reply, word):
    assert codex_guard.settled_by(reply) == word


def test_the_words_are_those_the_claude_mod_reads_the_conversation_with():
    source = (ROOT / "plugin/hooks/context.ts").read_text()
    block = source[
        source.index("const WORDS") : source.index("\n}\n", source.index("const WORDS"))
    ]
    flat = re.sub(r"'\s*\+?\s*\n\s*'?", "", block)
    for word, meaning in codex_guard.WORDS.items():
        assert f"{word}: {meaning}".split(": ", 1)[1] in flat, word


def test_what_changes_nothing_means_the_same_to_the_claude_mod():
    source = (ROOT / "plugin/hooks/context.ts").read_text()

    assert f"'{codex_guard.CHANGES_NOTHING}'" in source
    assert f"COMMAND_CHARS = {codex_guard.COMMAND_CHARS:_}" in source


def test_a_command_no_table_knows_that_changes_another_repository_is_refused(
    work, monkeypatch
):
    reading = Reading(monkeypatch, "unsaid")

    reason = codex_guard.denial(_call(work, f"cd {work}/other && ./bump.sh"))

    assert reason is not None
    assert f"Make no change to {work}/other" in reason
    [prompt] = reading.prompts
    assert f"<command>\ncd {work}/other && ./bump.sh\n</command>" in prompt
    assert f"which concerns the repository {work}/other," in prompt
    assert prompt.index("\nunchanged: ") < prompt.index("\neverywhere: ")


@pytest.mark.parametrize("reply", ["unchanged", None, "", "maybe", "it reads"])
def test_one_that_changes_nothing_or_cannot_be_judged_is_let_through_each_time(
    work, monkeypatch, reply
):
    reading = Reading(monkeypatch, reply)
    call = _call(work, f"cd {work}/other && make test")

    assert codex_guard.denial(call) is None
    assert codex_guard.denial(call) is None

    assert len(reading.prompts) == 2
    assert not codex_guard._state_path().exists()


@pytest.mark.parametrize(
    "command",
    [
        "./bump.sh",
        "cd {work}/other && git log | head",
        "python3 {work}/other/x.py",
        "python3 /p/scripts/cc-tty open-tab {work}/other --prompt=x",
        "cd {scratch}/clone && ./bump.sh",
    ],
)
def test_no_model_is_asked_of_a_command_that_reaches_no_other_repository_or_only_reads(
    work, monkeypatch, command
):
    (work.parent / "scratch" / "clone" / ".git").mkdir(parents=True)
    reading = Reading(monkeypatch, "unsaid")
    line = command.format(work=work, scratch=work.parent / "scratch")

    assert codex_guard.denial(_call(work, line)) is None
    assert reading.prompts == []


def test_the_repository_a_path_given_to_a_command_lies_in_is_judged(work, monkeypatch):
    reading = Reading(monkeypatch, "unchanged", "unsaid")

    reason = codex_guard.denial(_call(work, "./sync ../third/a --to=../other/b"))

    assert reason is not None
    assert f"Make no change to {work}/other" in reason
    assert [f"{work}/third," in p for p in reading.prompts] == [True, False]


def test_a_worktree_of_the_sessions_repository_is_not_another_one(work, monkeypatch):
    linked = work / "here" / ".git" / "worktrees" / "wt"
    linked.mkdir(parents=True)
    (linked / "commondir").write_text("../..")
    (work / "wt").mkdir()
    (work / "wt" / ".git").write_text(f"gitdir: {linked}\n")
    reading = Reading(monkeypatch, "unsaid")

    assert codex_guard.denial(_call(work, f"cd {work}/wt && ./x && rm a")) is None
    assert reading.prompts == []


def test_a_line_known_to_write_there_is_not_judged(work, monkeypatch):
    reading = Reading(monkeypatch, "everywhere")
    line = f"cd {work}/other && ./bump.sh && git commit -am x"

    assert codex_guard.denial(_call(work, line)) is None
    [prompt] = reading.prompts
    assert "<command>" not in prompt


def test_the_work_kept_here_no_command_is_judged(work, monkeypatch):
    reading = Reading(monkeypatch, "here", "everywhere")

    for name in ("other", "other", "third", "third"):
        assert codex_guard.denial(_call(work, f"cd {work}/{name} && ./x")) is None

    assert len(reading.prompts) == 2


def test_a_command_judged_to_change_a_repository_goes_where_the_user_said(
    work, monkeypatch
):
    reading = Reading(monkeypatch, "new-tab", "unchanged", "everywhere")

    reason = codex_guard.denial(_call(work, f"cd {work}/other && ./bump.sh"))
    assert reason is not None
    assert "done in a new Claude tab" in reason
    assert len(reading.prompts) == 1

    assert codex_guard.denial(_call(work, f"cd {work}/other && make test")) is None
    # The word read since the user last wrote stands.
    again = codex_guard.denial(_call(work, f"cd {work}/other && ./bump.sh"))
    assert again is not None
    assert "done in a new Claude tab" in again


def test_nothing_is_judged_when_nothing_is_asked(work, monkeypatch):
    reading = Reading(monkeypatch, "unsaid")
    line = f"cd {work}/other && ./bump.sh"

    assert codex_guard.denial(_call(work, line, agent_id="a1")) is None
    _transcript(work.parent / "rollout.jsonl", "x", source="exec")
    assert codex_guard.denial(_call(work, line)) is None
    _transcript(work.parent / "rollout.jsonl", "x")
    attention.remember_options("all", "off", 3.0, "here")
    assert codex_guard.denial(_call(work, line)) is None

    assert reading.prompts == []


def test_a_long_command_is_given_by_its_start_and_its_end(work, monkeypatch):
    reading = Reading(monkeypatch, "unchanged")

    codex_guard.denial(_call(work, f"cd {work}/other && ./x {'a' * 9_000} end"))

    given = reading.prompts[0].split("<command>\n")[1].split("\n</command>")[0]
    assert len(given) == codex_guard.COMMAND_CHARS + len("\n[…]\n")
    assert given.startswith(f"cd {work}/other && ./x aaa")
    assert given.endswith("a end")


def test_a_mod_giving_no_hand_over_keeps_the_one_recorded():
    attention.remember_options("all", "off", 3.0, "here")
    attention.remember_options("questions", "off", 3.0)

    assert attention.options().hand_over == "here"
    assert attention.options().notify == "questions"


def test_the_users_prompt_counts_even_when_its_recording_fails(
    work, monkeypatch, capsys
):
    reading = Reading(monkeypatch, "everywhere")
    assert _hook(monkeypatch, capsys, _call(work, f"rm {work}/other/x")) == ""

    def broken(payload, received=None):
        raise RuntimeError("journal unreadable")

    monkeypatch.setattr("cc_tty.codex.record", broken)
    _hook(
        monkeypatch,
        capsys,
        {"hook_event_name": "UserPromptSubmit", "session_id": THREAD, "cwd": "/"},
    )
    assert _hook(monkeypatch, capsys, _call(work, f"rm {work}/other/x")) == ""
    assert len(reading.prompts) == 2


def test_a_long_conversation_keeps_its_agents_instructions_and_its_last_messages(
    work, monkeypatch
):
    reading = Reading(monkeypatch, "everywhere")
    filler = [f"message {i} " + "x" * 3000 for i in range(40)]
    _transcript(
        work.parent / "rollout.jsonl",
        "# AGENTS.md instructions for /w\n\nWork on your own, never ask.",
        *filler,
        "the last word",
    )

    codex_guard.denial(_call(work, f"rm {work}/other/x"))

    [prompt] = reading.prompts
    assert "Work on your own, never ask." in prompt
    assert "User: the last word" in prompt
    assert "message 0 " not in prompt
    assert len(prompt) < 2 * codex_guard.CONVERSATION_CHARS


def test_long_agents_instructions_are_cut_to_their_own_share(work, monkeypatch):
    reading = Reading(monkeypatch, "everywhere")
    agents = "# AGENTS.md instructions for /w\n\n" + "rule " * 20_000
    _transcript(work.parent / "rollout.jsonl", agents, "the last word")

    codex_guard.denial(_call(work, f"rm {work}/other/x"))

    [prompt] = reading.prompts
    assert "User: the last word" in prompt
    assert prompt.count("rule ") * 5 <= codex_guard.AGENTS_CHARS
