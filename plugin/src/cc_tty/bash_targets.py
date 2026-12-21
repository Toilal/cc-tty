"""The places a Bash command line writes, read from its text alone, for the
cross-repository question: a courtesy before an agent changes another repository, not
a boundary. What runs out of sight stays unseen: `eval`, `bash -c`, scripts,
variables, a `cd` made by an earlier call.

The twin of the mod's `hooks/bash-targets.ts`: a change to one is made to the other,
its case in `tests/fixtures/bash-targets.ts`.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Optional

from cc_tty.shell import Op, Redirect, Token, Word, lex
from cc_tty.wrappers import at, basename, unwrap

_SEPARATORS = frozenset(("&&", "||", ";", "|", "&", "\n"))
_WRITING_REDIRECTS = frozenset((">", ">>", ">|", "&>", "&>>", "<>"))

Place = Optional[str]
"""Where commands run: a path as written, `.` the starting directory, none once a `cd`
went where the text does not say."""


@dataclass
class _Context:
    cwd: Place
    previous: Place
    stack: list[Place] = field(default_factory=list)

    def copy(self) -> _Context:
        return _Context(self.cwd, self.previous, list(self.stack))


def _place_of(origin: Place, path: str) -> Place:
    """`path` from `origin`, as written: absolute and home paths as they are."""
    if path.startswith(("/", "~/")) or path == "~":
        return path
    if origin is None:
        return None
    if path in (".", "./"):
        return origin
    return path if origin == "." else f"{origin}/{path}"


def _operands(
    args: Sequence[Word], values: Sequence[str] = ()
) -> tuple[list[Word], dict[str, Word]]:
    """The words of a command that are no options, `values` the options taking the
    next word; each with the option values met (`--prefix=x` or `--prefix x`)."""
    found: list[Word] = []
    options: dict[str, Word] = {}
    k = 0
    while k < len(args):
        arg = args[k]
        if arg.text == "--" and not arg.dynamic:
            found.extend(args[k + 1 :])
            break
        if arg.text.startswith("-") and arg.text != "-":
            eq = arg.text.find("=")
            name = arg.text[:eq] if eq > 0 else arg.text
            if name in values:
                if eq > 0:
                    options[name] = replace(arg, text=arg.text[eq + 1 :])
                else:
                    value = at(args, k + 1)
                    if value is not None:
                        options[name] = value
                    k += 1
            k += 1
            continue
        found.append(arg)
        k += 1
    return found, options


_GIT_WRITES = frozenset(
    (
        "commit",
        "push",
        "pull",
        "merge",
        "rebase",
        "reset",
        "checkout",
        "switch",
        "restore",
        "add",
        "rm",
        "mv",
        "cherry-pick",
        "revert",
        "apply",
        "am",
        "clean",
        "init",
        "submodule",
    )
)
_GIT_GLOBAL_VALUES = (
    "-C",
    "-c",
    "--git-dir",
    "--work-tree",
    "--namespace",
    "--exec-path",
    "--config-env",
)
_GIT_PLACES = ("-C", "--git-dir", "--work-tree")
_TAG_LISTING = re.compile(
    r"(?:-l|--list|-v|--verify|-n[0-9]*|--(?:no-)?contains|--(?:no-)?merged"
    r"|--points-at)(?:=|\Z)"
)
_BRANCH_WRITING = re.compile(
    r"(?:-[dDmMcCfu]|--delete|--move|--copy|--force|--set-upstream-to"
    r"|--unset-upstream|--edit-description)(?:=|\Z)"
)
_BRANCH_LISTING = re.compile(
    r"(?:-l|--list|-a|--all|-r|--remotes|-vv?|--show-current|--(?:no-)?contains"
    r"|--(?:no-)?merged|--points-at|--sort|--format|--column)(?:=|\Z)"
)
_WORKTREE_WRITES = frozenset(
    ("add", "remove", "move", "prune", "repair", "lock", "unlock")
)
_GIT_DIR_END = re.compile(r"(\A|/)\.git/*\Z")


def _git_writes(sub: str, rest: Sequence[str]) -> bool:
    positional = any(not a.startswith("-") for a in rest)
    first = rest[0] if rest else None
    if sub == "stash":
        return first not in ("list", "show")
    if sub == "tag":
        return not any(_TAG_LISTING.match(a) for a in rest) and (
            positional or any(a in ("-d", "--delete") for a in rest)
        )
    if sub == "branch":
        return any(_BRANCH_WRITING.match(a) for a in rest) or (
            positional and not any(_BRANCH_LISTING.match(a) for a in rest)
        )
    if sub == "worktree":
        return (first or "") in _WORKTREE_WRITES
    return sub in _GIT_WRITES


def _repository_of(git_dir: str) -> str:
    """The repository a `--git-dir` belongs to: the directory holding its `.git`."""
    return _GIT_DIR_END.sub("", git_dir, count=1) or (
        "/" if git_dir.startswith("/") else "."
    )


def _git(ctx: _Context, args: Sequence[Word], out: list[Place]) -> None:
    """Where git works: its `-C` directories, each from the one before, and from there
    the working tree and the repository that `--work-tree` and `--git-dir` name."""
    directory = "."
    work_tree = "."
    repository = "."
    k = 0
    while k < len(args):
        arg = args[k]
        if not arg.text.startswith("-"):
            break
        eq = arg.text.find("=")
        name = arg.text[:eq] if eq > 0 else arg.text
        if name not in _GIT_GLOBAL_VALUES:
            k += 1
            continue
        if eq > 0:
            value: Word | None = replace(arg, text=arg.text[eq + 1 :])
        else:
            k += 1
            value = at(args, k)
        k += 1
        if value is None or name not in _GIT_PLACES:
            continue
        if value.dynamic:
            return
        if name == "-C":
            moved = _place_of(directory, value.text)
            directory = directory if moved is None else moved
        elif name == "--work-tree":
            work_tree = value.text
        else:
            repository = _repository_of(value.text)
    sub = at(args, k)
    if sub is None or sub.dynamic:
        return
    if not _git_writes(sub.text, [a.text for a in args[k + 1 :]]):
        return
    origin = _place_of(ctx.cwd, directory)
    out.extend((_place_of(origin, work_tree), _place_of(origin, repository)))


@dataclass(frozen=True)
class _ProjectTool:
    writes: tuple[str, ...]
    dirs: tuple[str, ...]
    bare: bool = False


_PROJECT_TOOLS = {
    "npm": _ProjectTool(
        (
            "install",
            "i",
            "ci",
            "add",
            "remove",
            "rm",
            "uninstall",
            "un",
            "update",
            "up",
            "upgrade",
            "version",
            "publish",
            "link",
            "unlink",
            "prune",
            "dedupe",
        ),
        ("--prefix", "-C"),
    ),
    "pnpm": _ProjectTool(
        (
            "install",
            "i",
            "add",
            "remove",
            "rm",
            "uninstall",
            "un",
            "update",
            "up",
            "upgrade",
            "version",
            "publish",
            "link",
            "unlink",
            "prune",
            "dedupe",
        ),
        ("-C", "--dir", "--prefix"),
    ),
    "yarn": _ProjectTool(
        (
            "install",
            "add",
            "remove",
            "upgrade",
            "up",
            "version",
            "publish",
            "link",
            "unlink",
            "dedupe",
        ),
        ("--cwd",),
        bare=True,
    ),
    "bun": _ProjectTool(
        (
            "install",
            "i",
            "add",
            "a",
            "remove",
            "rm",
            "update",
            "upgrade",
            "publish",
            "link",
            "unlink",
        ),
        ("--cwd",),
    ),
    "uv": _ProjectTool(
        ("add", "remove", "lock", "sync", "version"), ("--directory", "--project")
    ),
    "pip": _ProjectTool(("install", "uninstall"), ()),
    "pip3": _ProjectTool(("install", "uninstall"), ()),
    "poetry": _ProjectTool(
        ("add", "remove", "lock", "install", "update"), ("-C", "--directory")
    ),
    "cargo": _ProjectTool(("add", "remove", "update", "fix", "fmt"), ("-C",)),
    "go": _ProjectTool(("get", "mod", "fmt"), ("-C",)),
    "gh": _ProjectTool(("pr", "release"), ()),
}

_GH_WRITES = frozenset(("create", "merge"))


def _project_tool(
    ctx: _Context, name: str, args: Sequence[Word], out: list[Place]
) -> bool:
    tool = _PROJECT_TOOLS.get(name)
    if tool is None:
        return False
    words, options = _operands(args, tool.dirs)
    texts = [w.text for w in words]
    sub = texts[0] if texts else None
    second = texts[1] if len(texts) > 1 else None
    if sub is None:
        writes = tool.bare
    elif name == "go" and sub == "mod":
        writes = second == "tidy"
    elif name == "gh":
        writes = (second or "") in _GH_WRITES
    else:
        writes = sub in tool.writes
    if not writes:
        return False
    found = (options.get(d) for d in tool.dirs)
    directory = next((w for w in found if w is not None), None)
    if directory is not None and directory.dynamic:
        return True
    out.append(_place_of(ctx.cwd, directory.text if directory else "."))
    return True


def _formatter(name: str, args: Sequence[Word]) -> list[Word] | None:
    """Formatters, writing the paths they are given or the directory they run in."""
    texts = [a.text for a in args]
    words, _ = _operands(args)
    if name == "ruff":
        sub = words[0] if words else None
        is_format = sub is not None and sub.text == "format"
        return words[1:] if is_format or "--fix" in texts else None
    if name == "black":
        return words
    if name == "prettier":
        return words if "--write" in texts or "-w" in texts else None
    if name == "eslint":
        return words if "--fix" in texts else None
    if name == "gofmt":
        return words if "-w" in texts else None
    return None


_PATH_COMMANDS: dict[str, tuple[str, ...]] = {
    "rm": (),
    "rmdir": (),
    "mkdir": ("-m", "--mode"),
    "touch": ("-d", "-t", "-r", "--date", "--reference"),
    "tee": (),
    "truncate": ("-s", "-r", "--size", "--reference"),
    "chmod": ("--reference",),
    "chown": ("--reference",),
    "chgrp": ("--reference",),
    "mv": ("-t", "-S", "--target-directory", "--suffix"),
    "cp": ("-t", "-S", "--target-directory", "--suffix"),
    "ln": ("-t", "-S", "--target-directory", "--suffix"),
}


def _path_command(name: str, args: Sequence[Word]) -> list[Word] | None:
    """Commands writing the paths they are given."""
    values = _PATH_COMMANDS.get(name)
    if values is None:
        return None
    words, options = _operands(args, values)
    target = options.get("-t") or options.get("--target-directory")
    if name in ("chmod", "chown", "chgrp"):
        return words if "--reference" in options else words[1:]
    if name == "mv":
        return [*words, target] if target else words
    if name in ("cp", "ln"):
        if target:
            return [target]
        if name == "ln" and len(words) == 1:
            return [Word(".")]
        return [words[-1]] if len(words) > 1 else []
    return words


_SED_FILE_OPTION = re.compile(r"--(?:expression|file)(?:=|\Z)")


def _in_place(name: str, args: Sequence[Word]) -> list[Word] | None:
    """`sed -i` and `perl -i`: the files they edit in place."""
    script = "ef" if name == "sed" else "eE"
    attached = "l" if name == "sed" else "MmIxdDCl0"
    editing = False
    scripted = False
    files: list[Word] = []
    k = 0
    while k < len(args):
        arg = args[k]
        t = arg.text
        if t == "--":
            files.extend(args[k + 1 :])
            break
        if t.startswith("--"):
            if t.startswith("--in-place"):
                editing = True
            elif _SED_FILE_OPTION.match(t):
                scripted = True
                if "=" not in t:
                    k += 1
            elif t == "--line-length":
                k += 1
            k += 1
            continue
        if t.startswith("-") and len(t) > 1:
            for j in range(1, len(t)):
                flag = t[j]
                if flag == "i":
                    editing = True
                    break
                if flag in script or flag in attached:
                    if flag in script:
                        scripted = True
                    if j == len(t) - 1 and (flag in script or name == "sed"):
                        k += 1
                    break
            k += 1
            continue
        files.append(arg)
        k += 1
    if not editing:
        return None
    return files if scripted else files[1:]


_CD_OPTION = re.compile(r"-[LPe@]+\Z")
_PATCH_VALUES = (
    "-d",
    "--directory",
    "-i",
    "--input",
    "-o",
    "--output",
    "-p",
    "-B",
    "-r",
    "-z",
    "-D",
    "-F",
    "-V",
)


def _moved_by(ctx: _Context, dirs: Sequence[Word]) -> _Context:
    """The context a command runs in: the line's own, or one of its own once a wrapper
    moved the command (`env -C dir`, `uv run --directory dir`)."""
    if not dirs:
        return ctx
    moved = ctx.copy()
    for d in dirs:
        moved.cwd = None if d.dynamic else _place_of(moved.cwd, d.text)
    return moved


def _simple_command(line: _Context, words: Sequence[Word], out: list[Place]) -> None:
    command = unwrap(words)
    head = at(words, command.head) if command else None
    if command is None or head is None:
        return
    ctx = _moved_by(line, command.dirs)
    name = basename(head.text)
    args = words[command.head + 1 :]

    def add(paths: Sequence[Word]) -> None:
        out.extend(_place_of(ctx.cwd, p.text) for p in paths if not p.dynamic)

    if name in ("cd", "pushd"):
        first = next(
            (k for k, a in enumerate(args) if not _CD_OPTION.match(a.text)), -1
        )
        first_word = at(args, first)
        target = (
            at(args, first + 1)
            if first_word is not None and first_word.text == "--"
            else first_word
        )
        before = ctx.cwd
        if name == "pushd":
            ctx.stack.append(before)
        if target is None:
            ctx.cwd = "~" if name == "cd" else ctx.cwd
        elif target.dynamic:
            ctx.cwd = None
        elif name == "cd" and target.text == "-":
            ctx.cwd = ctx.previous
        else:
            ctx.cwd = _place_of(before, target.text)
        ctx.previous = before
        return
    if name == "popd":
        ctx.previous = ctx.cwd
        if ctx.stack:
            ctx.cwd = ctx.stack.pop()
        return
    if name == "git":
        _git(ctx, args, out)
        return
    if _project_tool(ctx, name, args, out):
        return
    paths = _path_command(name, args)
    if paths is None and name in ("sed", "perl"):
        paths = _in_place(name, args)
    if paths is not None:
        add(paths)
        return
    if name == "patch":
        files, options = _operands(args, _PATCH_VALUES)
        directory = options.get("-d") or options.get("--directory")
        if directory is not None and directory.dynamic:
            return
        origin = _place_of(ctx.cwd, directory.text if directory else ".")
        file = files[0] if files else None
        if file is None:
            out.append(origin)
        elif not file.dynamic:
            out.append(_place_of(origin, file.text))
        return
    formatted = _formatter(name, args)
    if formatted is not None:
        if formatted:
            add(formatted)
        else:
            out.append(ctx.cwd)
        return
    if any(a.text in ("--fix", "--write") for a in args):
        out.append(ctx.cwd)


def _walk(
    ctx: _Context,
    tokens: Sequence[Token],
    k: int,
    out: list[Place],
    subshell: bool = False,
) -> int:
    """Walks a command list from `k`, up to its end or, in a `subshell`, the `)`
    closing it."""
    while k < len(tokens):
        token = tokens[k]
        if isinstance(token, Op):
            if token.op == ")" and subshell:
                return k
            if token.op == "(":
                k = _walk(ctx.copy(), tokens, k + 1, out, True) + 1
                continue
            k += 1
            continue
        words: list[Word] = []
        while k < len(tokens):
            t = tokens[k]
            if isinstance(t, Op) and (t.op in _SEPARATORS or t.op in ("(", ")")):
                break
            if isinstance(t, Redirect):
                target = tokens[k + 1] if k + 1 < len(tokens) else None
                if not isinstance(target, Word):
                    k += 1
                    continue
                k += 1
                for sub in target.subs:
                    _walk(ctx.copy(), sub, 0, out)
                if (
                    t.op in _WRITING_REDIRECTS
                    and not target.dynamic
                    and not target.text.startswith("/dev/")
                ):
                    out.append(_place_of(ctx.cwd, target.text))
                k += 1
                continue
            if isinstance(t, Word):
                for sub in t.subs:
                    _walk(ctx.copy(), sub, 0, out)
                words.append(t)
            k += 1
        _simple_command(ctx, words, out)
    return k


def bash_targets(command: str) -> list[str]:
    """The places a command line writes, as written; `.` is the starting directory."""
    out: list[Place] = []
    # What was read before a failure still stands.
    with contextlib.suppress(Exception):
        _walk(_Context(".", None), lex(command, 0, False).tokens, 0, out)
    return list(dict.fromkeys(p for p in out if p is not None))
