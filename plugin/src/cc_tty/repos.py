"""Which repository a path belongs to, worktrees counted with their main repository."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


def _git_marker(path: Path) -> Path | None:
    for directory in [path, *path.parents]:
        marker = directory / ".git"
        # `Path.exists` raises on a name too long, up to Python 3.11.
        if os.path.exists(marker):
            return marker
    return None


def _resolve(path: str | Path) -> tuple[Path, Path] | None:
    """The root of the repository holding `path` and the working tree `path` lies
    in, or None outside any repository.

    A linked worktree's `.git` is a file pointing at `<main>/.git/worktrees/<name>`,
    whose `commondir` leads back to the main `.git`: its root is the main working
    tree. A bare repository (`repo.git`, `.bare`) has no main working tree: the
    directory its worktrees share is their root.
    """
    start = Path(path).expanduser().resolve()
    marker = _git_marker(start)
    if marker is None:
        return None
    tree = marker.parent
    if marker.is_dir():
        return tree, tree
    try:
        gitdir_line = marker.read_text().strip()
    except OSError:
        return tree, tree
    if not gitdir_line.startswith("gitdir:"):
        return tree, tree
    gitdir = (tree / gitdir_line.removeprefix("gitdir:").strip()).resolve()
    try:
        common = (gitdir / (gitdir / "commondir").read_text().strip()).resolve()
    except OSError:
        return tree, tree
    return (common.parent if common.name == ".git" else common), tree


def repo_root(path: str | Path) -> Path | None:
    """What tells the repository holding `path` from another, or None outside any:
    the root of its main working tree, the directory of a bare one."""
    found = _resolve(path)
    return found[0] if found else None


def _has_working_tree(root: Path) -> bool:
    return (root / ".git").exists()


def session_directory(path: str | Path) -> Path | None:
    """Where a new session on the repository holding `path` starts: at its root,
    or, for a bare repository, in the worktree `path` lies in."""
    found = _resolve(path)
    if found is None:
        return None
    root, tree = found
    return root if _has_working_tree(root) else tree


def repo_name(root: Path) -> str:
    """What to call the repository at `root`: its directory's name; a bare one's
    without `.git` (`api.git`), or the name of the directory holding it when it is
    hidden there (`api/.bare`)."""
    if _has_working_tree(root):
        return root.name
    if root.name.startswith("."):
        return root.parent.name
    return root.name.removesuffix(".git")


def name_for(directory: str | Path) -> str:
    """The name of the repository holding `directory`, else the directory's."""
    root = repo_root(directory)
    return repo_name(root) if root else Path(directory).expanduser().resolve().name


def tree_name(directory: str | Path) -> str:
    """The name of the working tree holding `directory`, a linked worktree's its own,
    else the directory's."""
    found = _resolve(directory)
    return found[1].name if found else Path(directory).expanduser().resolve().name


def temp_dirs() -> list[Path]:
    return [Path(d).resolve() for d in {tempfile.gettempdir(), "/tmp", "/var/tmp"}]


def is_temporary(path: str | Path) -> bool:
    """Whether `path` lies in a temporary directory, as a Claude session's scratchpad
    and what it clones there do."""
    resolved = Path(path).expanduser().resolve()
    return any(resolved.is_relative_to(d) for d in temp_dirs())
