from __future__ import annotations

import json
import os
import shlex
from pathlib import Path

import pytest

from cc_tty import accounts, delegate, procs, registry, repos, runs
from cc_tty.claude import executable as real_executable


def _make_repo(path: Path) -> Path:
    (path / ".git").mkdir(parents=True)
    return path


def _make_worktree(main: Path, path: Path, name: str) -> Path:
    gitdir = main / ".git" / "worktrees" / name
    gitdir.mkdir(parents=True)
    (gitdir / "commondir").write_text("../..\n")
    path.mkdir(parents=True)
    (path / ".git").write_text(f"gitdir: {gitdir}\n")
    return path


def _write_live_session(
    config_dir: Path,
    session_id: str,
    cwd: Path,
    name: str | None = None,
    remote_control: bool = False,
) -> None:
    sessions = config_dir / "sessions"
    sessions.mkdir(parents=True, exist_ok=True)
    pid = os.getpid()
    entry = {
        "pid": pid,
        "sessionId": session_id,
        "cwd": str(cwd),
        "procStart": procs.proc_start(pid),
        "kind": "interactive",
        "name": name,
        "bridgeSessionId": f"session_{session_id}" if remote_control else None,
    }
    (sessions / f"{session_id}.json").write_text(json.dumps(entry))


def test_repo_root_of_nested_path(isolated_home: Path) -> None:
    repo = _make_repo(isolated_home / "repo")
    (repo / "src").mkdir()

    assert repos.repo_root(repo / "src" / "new_file.py") == repo.resolve()


def test_repo_root_of_worktree_is_main_repo(isolated_home: Path) -> None:
    repo = _make_repo(isolated_home / "repo")
    worktree = _make_worktree(repo, repo / ".claude" / "worktrees" / "wt", "wt")

    assert repos.repo_root(worktree) == repo.resolve()


def _make_bare(path: Path) -> Path:
    path.mkdir(parents=True)
    (path / "HEAD").write_text("ref: refs/heads/main\n")
    return path


def _make_bare_worktree(bare: Path, path: Path, name: str) -> Path:
    gitdir = bare / "worktrees" / name
    gitdir.mkdir(parents=True)
    (gitdir / "commondir").write_text("../..\n")
    path.mkdir(parents=True)
    (path / ".git").write_text(f"gitdir: {gitdir}\n")
    return path


def test_the_worktrees_of_a_bare_repository_have_one_root(isolated_home: Path) -> None:
    bare = _make_bare(isolated_home / "api.git")
    main = _make_bare_worktree(bare, isolated_home / "api-main", "api-main")
    feature = _make_bare_worktree(bare, isolated_home / "api-feature", "api-feature")
    (feature / "src").mkdir()

    assert repos.repo_root(main) == bare.resolve()
    assert repos.repo_root(feature / "src" / "new_file.py") == bare.resolve()


def test_the_worktrees_beside_a_hidden_bare_repository_have_one_root(
    isolated_home: Path,
) -> None:
    bare = _make_bare(isolated_home / "api" / ".bare")
    main = _make_bare_worktree(bare, isolated_home / "api" / "main", "main")
    feature = _make_bare_worktree(bare, isolated_home / "api" / "feature", "feature")

    assert repos.repo_root(main) == repos.repo_root(feature) == bare.resolve()


def test_a_submodule_is_its_own_repository(isolated_home: Path) -> None:
    repo = _make_repo(isolated_home / "repo")
    gitdir = repo / ".git" / "modules" / "lib"
    gitdir.mkdir(parents=True)
    submodule = repo / "lib"
    submodule.mkdir()
    (submodule / ".git").write_text("gitdir: ../.git/modules/lib\n")

    assert repos.repo_root(submodule) == submodule.resolve()
    assert repos.session_directory(submodule) == submodule.resolve()


def test_a_session_on_a_repository_starts_at_its_root_or_in_a_bare_one_s_worktree(
    isolated_home: Path,
) -> None:
    repo = _make_repo(isolated_home / "repo")
    linked = _make_worktree(repo, isolated_home / "repo-wt", "wt")
    bare = _make_bare(isolated_home / "api.git")
    feature = _make_bare_worktree(bare, isolated_home / "api-feature", "api-feature")
    (feature / "src").mkdir()

    assert repos.session_directory(repo / "src") == repo.resolve()
    assert repos.session_directory(linked) == repo.resolve()
    assert repos.session_directory(feature / "src" / "a.py") == feature.resolve()
    assert repos.session_directory(isolated_home) is None


def test_a_repository_is_called_by_its_directory_a_bare_one_without_its_suffix(
    isolated_home: Path,
) -> None:
    repo = _make_repo(isolated_home / "repo")
    hidden_repo = _make_repo(isolated_home / ".dotfiles")
    suffixed = _make_bare(isolated_home / "api.git")
    feature = _make_bare_worktree(suffixed, isolated_home / "api-feature", "feature")
    hidden = _make_bare(isolated_home / "web" / ".bare")
    main = _make_bare_worktree(hidden, isolated_home / "web" / "main", "main")
    plain = isolated_home / ".config"
    plain.mkdir()

    assert repos.name_for(repo / "src") == "repo"
    assert repos.name_for(hidden_repo) == ".dotfiles"
    assert repos.name_for(feature) == "api"
    assert repos.name_for(main) == "web"
    assert repos.name_for(plain) == ".config"
    assert delegate.session_name_for(main) == "web"


def test_route_lists_the_sessions_on_the_other_worktrees_of_a_bare_repository(
    isolated_home: Path,
) -> None:
    bare = _make_bare(isolated_home / "api.git")
    main = _make_bare_worktree(bare, isolated_home / "api-main", "api-main")
    feature = _make_bare_worktree(bare, isolated_home / "api-feature", "api-feature")
    _write_live_session(isolated_home / ".claude", "on-main", main, name="api")

    found = delegate.route(str(feature / "src" / "a.py"))

    assert found.root == str(bare.resolve())
    assert found.directory == str(feature.resolve())
    assert [s.session_id for s in found.sessions] == ["on-main"]


def test_repo_root_outside_repo(isolated_home: Path) -> None:
    assert repos.repo_root(isolated_home) is None


def test_unique_session_name() -> None:
    assert delegate.unique_session_name("api", ["web"]) == "api"
    assert delegate.unique_session_name("api", ["api", "api2", None]) == "api3"


@pytest.fixture(autouse=True)
def not_in_claude(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(procs, "find_claude_pid", lambda: None)


def test_route_lists_sessions_of_the_repo(isolated_home: Path) -> None:
    repo = _make_repo(isolated_home / "repo")
    worktree = _make_worktree(repo, repo / ".claude" / "worktrees" / "wt", "wt")
    other = _make_repo(isolated_home / "other")
    config = isolated_home / ".claude"
    _write_live_session(config, "in-repo", repo, name="repo")
    _write_live_session(config, "in-worktree", worktree, name="repo2")
    _write_live_session(config, "elsewhere", other, name="other")

    found = delegate.route(str(repo / "src"))

    assert found.root == found.directory == str(repo.resolve())
    assert {s.session_id for s in found.sessions} == {"in-repo", "in-worktree"}
    assert delegate.session_name_for(repo) == "repo3"


def test_a_hand_over_outside_any_repository_drops_the_prefix_in_its_own_directory(
    isolated_home: Path,
) -> None:
    notes, drafts = isolated_home / "notes", isolated_home / "drafts"
    notes.mkdir()
    drafts.mkdir()
    _write_live_session(isolated_home / ".claude", "notes-id", notes, name="todo")

    assert delegate.session_name_for(notes, "notes-id") == "notes"
    assert delegate.session_name_for(drafts, "notes-id") == "todo > drafts"


def test_route_tells_the_session_each_was_handed_a_task_by(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> None:
    repo = _make_repo(isolated_home / "repo")
    other = _make_repo(isolated_home / "other")
    config = isolated_home / ".claude"
    _write_live_session(config, "opened-for-a-task", repo)
    environment = {"CC_TTY_HANDED_OVER_BY": "web-id"}
    monkeypatch.setattr(procs, "environ_var", lambda pid, name: environment.get(name))

    assert [s.handed_over_by for s in delegate.route(str(repo)).sessions] == ["web-id"]

    _write_live_session(config, "opened-by-hand", other)
    environment.clear()

    assert [s.handed_over_by for s in delegate.route(str(other)).sessions] == [None]


def test_route_excludes_own_session(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> None:
    repo = _make_repo(isolated_home / "repo")
    _write_live_session(isolated_home / ".claude", "me", repo)
    monkeypatch.setattr(procs, "find_claude_pid", os.getpid)

    assert delegate.route(str(repo)).sessions == []


def test_route_tells_a_repository_in_a_temporary_directory(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> None:
    scratchpad = isolated_home / "tmp" / "claude-1000" / "scratchpad"
    clone = _make_repo(scratchpad / "pts")
    project = _make_repo(isolated_home / "projects" / "api")
    monkeypatch.setattr(repos, "temp_dirs", lambda: [(isolated_home / "tmp").resolve()])

    assert delegate.route(str(clone / "data")).temporary
    assert not delegate.route(str(project)).temporary


def test_auto_name_after_the_repository_numbered_when_taken(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> None:
    from cc_tty.commands.auto_name import suggested_name

    repo = _make_repo(isolated_home / "api")
    config = isolated_home / ".claude"
    _write_live_session(config, "other", repo, name="api")
    monkeypatch.setattr(procs, "find_claude_pid", lambda: 999_999)

    assert suggested_name(str(repo / "src")) == "api2"


def test_auto_name_keeps_an_existing_name(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> None:
    from cc_tty.commands.auto_name import suggested_name

    repo = _make_repo(isolated_home / "api")
    _write_live_session(isolated_home / ".claude", "me", repo, name="mine")
    monkeypatch.setattr(procs, "find_claude_pid", os.getpid)

    assert suggested_name() is None


def test_auto_name_leaves_a_session_in_a_tab_cc_tty_opened(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> None:
    from cc_tty.commands.auto_name import suggested_name

    repo = _make_repo(isolated_home / "api")
    _write_live_session(isolated_home / ".claude", "me", repo)
    monkeypatch.setattr(procs, "find_claude_pid", os.getpid)
    assert suggested_name() == "api"
    monkeypatch.setattr(
        procs,
        "environ_var",
        lambda pid, name: "r1" if name == runs.RUN_ID_ENV else None,
    )

    assert suggested_name() is None


@pytest.mark.parametrize(
    ("command", "name", "expected"),
    [
        ('claude "/autopilot 2435"', "autopilot #2435", "autopilot #2435"),
        ('claude "/autopilot 2435"', None, "api"),
    ],
)
def test_auto_name_in_a_command_tab_takes_the_tab_s_name(
    monkeypatch: pytest.MonkeyPatch,
    isolated_home: Path,
    command: str,
    name: str | None,
    expected: str,
) -> None:
    from cc_tty.commands.auto_name import suggested_name

    repo = _make_repo(isolated_home / "api")
    _write_live_session(isolated_home / ".claude", "me", repo)
    monkeypatch.setattr(procs, "find_claude_pid", os.getpid)
    record = runs.create("command", repo, command, name)
    monkeypatch.setenv(runs.RUN_ID_ENV, record.run_id)

    assert suggested_name() == expected


@pytest.mark.parametrize(("source", "named"), [("startup", True), ("resume", False)])
def test_auto_name_follows_how_the_start_hook_recorded_the_session(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path, source: str, named: bool
) -> None:
    from cc_tty.commands.auto_name import suggested_name

    repo = _make_repo(isolated_home / "api")
    _write_live_session(isolated_home / ".claude", "me", repo)
    monkeypatch.setattr(procs, "find_claude_pid", os.getpid)
    monkeypatch.setattr(registry, "is_interactive_session", lambda: True)
    registry.record_start({"session_id": "me", "cwd": str(repo), "source": source})

    assert suggested_name() == ("api" if named else None)


@pytest.mark.parametrize(
    ("surface_id", "term_program", "inside"),
    [("0x1a", "vscode", False), (None, "ghostty", True), ("0x1a", None, True)],
)
def test_a_live_session_is_in_ghostty_by_the_one_rule(
    monkeypatch: pytest.MonkeyPatch,
    isolated_home: Path,
    surface_id: str | None,
    term_program: str | None,
    inside: bool,
) -> None:
    from cc_tty import sessions

    _write_live_session(isolated_home / ".claude", "s1", isolated_home)
    environment = {"GHOSTTY_SURFACE_ID": surface_id, "TERM_PROGRAM": term_program}
    monkeypatch.setattr(procs, "environ_var", lambda pid, name: environment.get(name))

    (session,) = sessions.live()

    assert session.in_supported_terminal is inside
    assert session.terminal_id == (surface_id if inside else None)


def test_auto_name_can_be_turned_off(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> None:
    from cc_tty.commands.auto_name import suggested_name

    monkeypatch.setenv("CC_TTY_AUTO_NAME", "0")

    assert suggested_name(str(_make_repo(isolated_home / "api"))) is None


def test_claude_default_names_are_not_kept(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> None:
    from cc_tty.commands.auto_name import is_default_name, suggested_name

    repo = _make_repo(isolated_home / "myapp")
    _write_live_session(isolated_home / ".claude", "me", repo, name="myapp-03")
    monkeypatch.setattr(procs, "find_claude_pid", os.getpid)

    assert is_default_name("myapp-03", str(repo))
    assert is_default_name("myapp-4c", str(repo))
    assert not is_default_name("myapp2", str(repo))
    assert suggested_name() == "myapp"


def test_a_new_session_starts_without_this_account(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/cfg/work")

    assert delegate.claude_command(Path("/repo/api"), "api") == "claude --name api"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("api", "claude --name api --remote-control=api"),
        ("web > api", "claude --name 'web > api' '--remote-control=web > api'"),
        ("-scratch", "claude --name -scratch --remote-control=-scratch"),
        (None, "claude --remote-control"),
    ],
)
def test_a_session_with_remote_control_takes_its_name_as_one_argument(
    name: str | None, expected: str
) -> None:
    assert delegate.claude_command(Path("/repo/api"), name, True) == expected


@pytest.mark.parametrize("prompt", ["- fix the build", "--name=x do it", "hi"])
def test_the_prompt_comes_after_a_double_dash(prompt: str) -> None:
    command = delegate.claude_command(Path("/repo/api"), "api")
    record = runs.create("claude", "/repo/api", command, "api", prompt=prompt)

    assert shlex.split(record.command_line) == ["claude", "--name", "api", "--", prompt]


def test_a_new_session_can_keep_this_account(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CC_TTY_SAME_ACCOUNT", "1")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/cfg/my work")

    assert delegate.claude_command(Path("/repo/api"), "api") == (
        "export CLAUDE_CONFIG_DIR='/cfg/my work' && claude --name api"
    )


def test_keeping_the_default_account_stops_claude_switch_from_picking_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CC_TTY_SAME_ACCOUNT", "1")

    assert delegate.claude_command(Path("/repo/api"), "api") == (
        "unset CLAUDE_CONFIG_DIR; export CLAUDE_ACC_RUN_DEFAULT=1 && claude --name api"
    )


def _record_own_session(monkeypatch: pytest.MonkeyPatch, **options: str) -> None:
    monkeypatch.setattr(procs, "find_claude_pid", os.getpid)
    for key, value in options.items():
        monkeypatch.setenv(f"CLAUDE_PLUGIN_OPTION_{key.upper()}", value)
    registry.record_start({"session_id": "own", "cwd": "/repo"})
    for key in options:
        monkeypatch.delenv(f"CLAUDE_PLUGIN_OPTION_{key.upper()}")


def test_the_plugin_option_keeps_the_account(monkeypatch: pytest.MonkeyPatch) -> None:
    _record_own_session(monkeypatch, same_account="true")

    assert delegate.keeps_account()


def test_the_plugin_option_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    _record_own_session(monkeypatch)

    assert not delegate.keeps_account()


def test_the_environment_overrides_the_plugin_option(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _record_own_session(monkeypatch, same_account="true")
    monkeypatch.setenv("CC_TTY_SAME_ACCOUNT", "0")

    assert not delegate.keeps_account()


def test_an_option_changed_during_the_session_applies_after_a_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _record_own_session(monkeypatch)
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_SAME_ACCOUNT", "true")
    registry.record_turn({"session_id": "own"})

    assert delegate.keeps_account()


def test_a_session_the_plugin_was_loaded_into_gets_its_options_after_a_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(procs, "find_claude_pid", os.getpid)
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_SAME_ACCOUNT", "true")
    registry.record_turn({"session_id": "late", "cwd": "/repo"})
    monkeypatch.delenv("CLAUDE_PLUGIN_OPTION_SAME_ACCOUNT")

    assert registry.get("late") is not None
    assert delegate.keeps_account()


def test_tabs_run_claude_switch_wrapper_when_installed(
    monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> None:
    monkeypatch.setattr("shutil.which", lambda name: "/usr/local/bin/claude")
    assert real_executable() == "/usr/local/bin/claude"

    wrapper = isolated_home / ".claude-switch" / "bin" / "claude"
    wrapper.parent.mkdir(parents=True)
    wrapper.write_text("#!/bin/sh\n")
    wrapper.chmod(0o755)

    assert real_executable() == str(wrapper)


def test_a_new_session_starts_on_the_account_a_new_terminal_there_picks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/cfg/this")
    asked = []

    def picks(directory: Path) -> str:
        asked.append(directory)
        return "/cfg/perso"

    monkeypatch.setattr(accounts, "new_terminal_config_dir", picks)

    assert delegate.claude_command(Path("/repo/api"), "api") == (
        "export CLAUDE_CONFIG_DIR=/cfg/perso && claude --name api"
    )
    assert asked == [Path("/repo/api")]


def test_keeping_this_account_wins_over_what_a_new_terminal_picks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CC_TTY_SAME_ACCOUNT", "1")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/cfg/this")
    monkeypatch.setattr(accounts, "new_terminal_config_dir", lambda d: "/cfg/perso")

    assert delegate.claude_command(Path("/repo/api"), "api") == (
        "export CLAUDE_CONFIG_DIR=/cfg/this && claude --name api"
    )


def _write_entry(config_dir: Path, **entry: object) -> None:
    sessions = config_dir / "sessions"
    sessions.mkdir(parents=True, exist_ok=True)
    pid = os.getpid()
    entry = {"pid": pid, "procStart": procs.proc_start(pid), "cwd": "/repo", **entry}
    (sessions / f"{entry['sessionId']}.json").write_text(json.dumps(entry))


def test_a_conversation_moved_to_the_background_is_known_by_its_tab(
    isolated_home: Path,
) -> None:
    from cc_tty import sessions

    config = isolated_home / ".claude"
    _write_entry(config, sessionId="tab", kind="interactive", parkedJobId="job1")
    _write_entry(config, sessionId="moved", kind="bg", jobId="job1")
    _write_entry(config, sessionId="other", kind="interactive")

    assert sessions.canonical_id("moved") == "tab"
    assert sessions.canonical_id("tab") == "tab"
    assert sessions.canonical_id("other") == "other"
    assert sessions.canonical_id("unknown") == "unknown"


def test_the_tab_of_a_moved_conversation_is_remembered(isolated_home: Path) -> None:
    from cc_tty import registry, sessions

    config = isolated_home / ".claude"
    _write_entry(config, sessionId="tab", kind="interactive", parkedJobId="job1")
    _write_entry(config, sessionId="moved", kind="bg", jobId="job1")
    registry.SessionRecord(session_id="tab", cwd="/repo").save()

    sessions.canonical_id("moved")

    assert registry.get("tab").parked_into == "moved"  # type: ignore[union-attr]


def test_config_dirs_come_from_the_index_without_loading_a_record(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cc_tty import sessions

    registry.SessionRecord(session_id="a", cwd="/repo", config_dir="/cfg/a").save()
    registry.SessionRecord(session_id="b", cwd="/repo", config_dir="/cfg/b").save()
    before = sorted(sessions.known_config_dirs()[1:])
    monkeypatch.setattr(
        registry.SessionRecord, "load", lambda path: pytest.fail("record loaded")
    )

    dirs = sessions.known_config_dirs()

    assert dirs[0] is None
    assert sorted(dirs[1:]) == before == ["/cfg/a", "/cfg/b"]


def test_a_session_under_a_new_config_dir_is_live_once_started(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cc_tty import sessions

    work = isolated_home / "work"
    sessions.known_config_dirs()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(work))
    registry.record_start({"session_id": "s1", "cwd": "/repo"})
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    _write_entry(work, sessionId="s1", kind="interactive")
    monkeypatch.setattr(
        registry.SessionRecord, "load", lambda path: pytest.fail("record loaded")
    )

    assert [s.session_id for s in sessions.live()] == ["s1"]
