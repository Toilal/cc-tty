from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import cc_tty
from cc_tty import selfcmd
from tests.conftest import real_detached

# Standard modules the CLI imports once its own code is on `sys.path`.
DECOYS = ("argparse", "importlib", "typing", "types", "json", "signal", "shlex")
DECOY = 'open({marker!r}, "w").close()\nraise ImportError({name!r})\n'


def _directory_with_decoys(directory: Path) -> Path:
    """A directory whose files are named like standard modules: each one leaves a
    marker when imported, then fails."""
    directory.mkdir()
    for name in DECOYS:
        marker = str(directory / f"{name}.imported")
        (directory / f"{name}.py").write_text(DECOY.format(marker=marker, name=name))
    return directory


# Coverage measures the children of the tests through the environment: these ones
# must start as they do for a user, and one runs a copy of the package.
NOT_INHERITED = ("PYTHON", "COVERAGE_", "COV_")


def _run(argv: list[str], cwd: Path, **env: str) -> subprocess.CompletedProcess[str]:
    kept = {k: v for k, v in os.environ.items() if not k.startswith(NOT_INHERITED)}
    return subprocess.run(
        argv, cwd=cwd, env={**kept, **env}, capture_output=True, text=True, timeout=30
    )


@pytest.mark.spawns
def test_a_file_of_the_current_directory_never_stands_in_for_a_standard_module(
    tmp_path: Path,
) -> None:
    repository = _directory_with_decoys(tmp_path / "repository")

    done = _run(selfcmd.argv("--version"), repository)

    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == cc_tty.__version__
    assert not list(repository.glob("*.imported"))


@pytest.mark.spawns
def test_the_same_command_without_isolation_imports_the_file(tmp_path: Path) -> None:
    """What the test above guards against: it proves nothing unless the CLI imports
    one of the modules the directory shadows."""
    repository = _directory_with_decoys(tmp_path / "repository")
    isolated = selfcmd.argv("--version")
    exposed = [arg for arg in isolated if arg != "-I"]

    done = _run(exposed, repository)

    assert exposed != isolated
    assert done.returncode != 0
    assert list(repository.glob("*.imported"))


@pytest.mark.spawns
def test_a_package_found_through_the_environment_runs_its_own_code(
    tmp_path: Path,
) -> None:
    """Isolation drops `PYTHONPATH` and the user's site directory: the command names
    the folder its package was loaded from, as an install there needs."""
    site = tmp_path / "site"
    shutil.copytree(selfcmd.PACKAGE, site / "cc_tty")
    (site / "cc_tty" / "__init__.py").write_text('__version__ = "0+elsewhere"\n')
    repository = _directory_with_decoys(tmp_path / "repository")
    ask = "import json; from cc_tty import selfcmd; "
    ask += "print(json.dumps(selfcmd.argv('--version')))"

    asked = _run([sys.executable, "-c", ask], tmp_path, PYTHONPATH=str(site))
    done = _run(json.loads(asked.stdout), repository, PYTHONPATH=str(repository))

    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "0+elsewhere"
    assert not list(repository.glob("*.imported"))


def test_the_command_runs_this_interpreter_isolated() -> None:
    argv = selfcmd.argv("exec-run", "0123456789ab")

    assert argv[:3] == [sys.executable, "-I", "-c"]
    assert repr(str(selfcmd.SRC)) in argv[3]
    assert argv[3].endswith("main(['exec-run', '0123456789ab']))")


def test_a_detached_command_outlives_its_caller_and_keeps_none_of_its_streams(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started: list[tuple[list[str], dict[str, object]]] = []
    monkeypatch.setattr(
        selfcmd.subprocess, "Popen", lambda argv, **how: started.append((argv, how))
    )

    real_detached("tidy", "--prune")

    [(argv, how)] = started
    assert argv == selfcmd.argv("tidy", "--prune")
    assert how.pop("start_new_session") is True
    assert how == dict.fromkeys(("stdin", "stdout", "stderr"), subprocess.DEVNULL)
