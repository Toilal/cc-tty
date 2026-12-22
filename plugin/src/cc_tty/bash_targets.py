"""The places a Bash command line writes, and those a command it runs may change without
the tables here knowing, read from its text alone, for the cross-repository question: a
courtesy before an agent changes another repository, not a boundary. What runs out of
sight stays unseen: `eval`, `bash -c`, scripts, variables, a `cd` made by an earlier
call.

The twin of the mod's `hooks/bash-targets.ts`: a change to one is made to the other,
its case in `tests/fixtures/bash-targets.ts`.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from itertools import takewhile
from typing import Optional

from cc_tty.shell import Op, Token, Word, lex
from cc_tty.wrappers import at, basename, options_of, unwrap

_WRITING_REDIRECTS = frozenset((">", ">>", ">|", "&>", "&>>", "<>"))

Place = Optional[str]
"""Where commands run: a path as written, `.` the starting directory, none once a `cd`
went where the text does not say."""


@dataclass(frozen=True)
class _Stack:
    """The directories `pushd` left, the last one first."""

    place: Place
    below: _Stack | None


@dataclass(frozen=True)
class _Context:
    cwd: Place
    previous: Place
    stack: _Stack | None = None


@dataclass
class _Found:
    writes: list[Place] = field(default_factory=list)
    """The places a command line writes."""
    judged: list[Place] = field(default_factory=list)
    """Those a command no table knows may change, for a model to tell."""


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
    """The words of a command that are no options, `values` the options taking a value;
    each with the option values met (`--prefix=x`, `--prefix x`, `-tx` or `-ft x`)."""
    found: list[Word] = []
    options: dict[str, Word] = {}
    k = 0
    while k < len(args):
        arg = args[k]
        if arg.text == "--" and not arg.dynamic:
            found.extend(args[k + 1 :])
            break
        if arg.text.startswith("-") and arg.text != "-":
            read = options_of(arg, values)
            value = read.value
            if read.takes_next:
                k += 1
                value = at(args, k)
            if value is not None and read.names[-1] in values:
                options[read.names[-1]] = value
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


def _git(ctx: _Context, args: Sequence[Word]) -> list[Place]:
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
            return []
        if name == "-C":
            moved = _place_of(directory, value.text)
            directory = directory if moved is None else moved
        elif name == "--work-tree":
            work_tree = value.text
        else:
            repository = _repository_of(value.text)
    sub = at(args, k)
    if sub is None or sub.dynamic:
        return []
    if not _git_writes(sub.text, [a.text for a in args[k + 1 :]]):
        return []
    origin = _place_of(ctx.cwd, directory)
    return [_place_of(origin, work_tree), _place_of(origin, repository)]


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


def _project_tool(ctx: _Context, name: str, args: Sequence[Word]) -> list[Place] | None:
    tool = _PROJECT_TOOLS.get(name)
    if tool is None:
        return None
    words, options = _operands(args, tool.dirs)
    texts = [w.text for w in words]
    sub = texts[0] if texts else None
    second = texts[1] if len(texts) > 1 else None
    if name == "cargo" and sub == "fmt" and any(a.text == "--check" for a in args):
        return []
    if sub is None:
        writes = tool.bare
    elif name == "go" and sub == "mod":
        writes = second == "tidy"
    elif name == "gh":
        writes = (second or "") in _GH_WRITES
    else:
        writes = sub in tool.writes
    if not writes:
        return None
    found = (options.get(d) for d in tool.dirs)
    directory = next((w for w in found if w is not None), None)
    if directory is not None and directory.dynamic:
        return []
    return [_place_of(ctx.cwd, directory.text if directory else ".")]


def _only_checks(name: str, args: Sequence[Word]) -> bool:
    """Whether a formatter only tells what it would change."""
    if name not in ("black", "ruff"):
        return False
    options = takewhile(lambda text: text != "--", (a.text for a in args))
    return any(option in ("--check", "--diff") for option in options)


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


_READING = (
    "cat head tail less more bat batcat nl tac rev od hexdump strings grep egrep "
    "fgrep zgrep rg ag ack ls eza exa stat file du df lsof wc uniq cut tr paste "
    "join column fold comm cmp diff jq cksum md5sum sha1sum sha256sum sha512sum "
    "basename dirname realpath readlink pwd date cal seq expr sleep yes which "
    "whereis man id whoami hostname uname nproc free uptime ps pgrep pkill kill "
    "killall printenv tput clear echo printf test [ [[ true false : . source "
    "export set unset local declare typeset readonly read mapfile readarray let "
    "shift return exit break continue wait trap type hash help history alias "
    "unalias shopt umask ulimit getopts jobs fg bg disown dirs times sed prettier "
    "eslint gofmt cc-tty "
)
_READERS: dict[str, str | None] = {
    **dict.fromkeys(_READING.split()),
    "find": r"-(?:delete|exec|execdir|ok|okdir|fprint0?|fprintf|fls)\Z",
    "fd": r"(?:-[xX]|--exec(?:-batch)?)\Z",
    "sort": r"-\w*o|--output",
    "tree": r"-o|--output",
    "awk": r"-i|--in",
    "gawk": r"-i|--in",
    "yq": r"-\w*i|--in-?place",
    "xxd": r"-\w*r",
}
"""Commands known only to read, but under the options given; the formatters among them
have their writing forms read before."""

_NODE_VALUED = ("-r", "--require", "--import", "--loader", "-C", "--conditions")
_SHELL_VALUED = ("-o", "-O", "--rcfile", "--init-file")


@dataclass(frozen=True)
class _Interpreter:
    """A program running the script it is given."""

    valued: tuple[str, ...]
    """Options taking a value."""
    attached: tuple[str, ...] = ()
    """Options whose value is only ever the rest of the word: `-MDBI`."""
    code: tuple[str, ...] = ()
    """Options giving what it runs in place of a script: `-c code`, `-m module`."""


_PYTHON = _Interpreter(("-W", "-X", "--check-hash-based-pycs"), code=("-c", "-m"))
_NODE = _Interpreter(_NODE_VALUED, code=("-e", "-p", "--eval", "--print"))
_INTERPRETERS = {
    "python": _PYTHON,
    "pypy": _PYTHON,
    **dict.fromkeys(("node", "tsx", "ts-node"), _NODE),
    "ruby": _Interpreter(
        ("-I", "-r", "-C", "-E"),
        attached=("-0", "-F", "-K", "-T", "-W", "-i", "-x"),
        code=("-e",),
    ),
    "perl": _Interpreter(
        ("-I",),
        attached=("-0", "-C", "-D", "-F", "-M", "-d", "-i", "-l", "-m", "-x"),
        code=("-e", "-E"),
    ),
    "php": _Interpreter(("-c", "-d", "-z"), code=("-r", "-f")),
    "lua": _Interpreter(("-l",), code=("-e",)),
    "Rscript": _Interpreter((), code=("-e",)),
    "osascript": _Interpreter(("-l",), code=("-e",)),
    **dict.fromkeys(
        ("bash", "sh", "zsh", "dash", "ksh", "fish"), _Interpreter(_SHELL_VALUED)
    ),
}
_VERSIONED = re.compile(r"(python|pypy)[0-9.]+\Z")
_NAMED_VALUE = re.compile(r"-{0,2}[A-Za-z0-9_.-]+=(.*)\Z")
_GLUED_PATH = re.compile(r"-[A-Za-z0-9_]((?:\.{1,2}|~)?/.*|\.\.)\Z")
_LEAVES = re.compile(r"/|~(?:/|\Z)|(?:.*/)?\.\.(?:/|\Z)")


def _script_at(name: str, args: Sequence[Word]) -> int:
    """Where the script an interpreter runs stands among its words, or the code it is
    given; -1 for none, or another program."""
    interpreter = _INTERPRETERS.get(_VERSIONED.sub(r"\1", name))
    if interpreter is None:
        return -1
    valued = interpreter.valued + interpreter.code
    k = 0
    while k < len(args):
        arg = args[k]
        if not arg.text.startswith("-") or arg.text == "-":
            return k
        options = options_of(arg, valued, interpreter.attached)
        if options.names and options.names[-1] in interpreter.code:
            return k + 1 if options.takes_next else k
        k += 2 if options.takes_next else 1
    return -1


def _reached(ctx: _Context, name: str, args: Sequence[Word]) -> list[Place]:
    """The places a command no table knows may change: the directory it runs in and the
    paths it is given, an option's value included. The program names none, nor does the
    script an interpreter runs: a tool kept in a repository does not work on it."""
    script = _script_at(name, args)
    run = at(args, script)
    if run is not None and basename(run.text) == "cc-tty":
        return []
    places = [ctx.cwd]
    for k, arg in enumerate(args):
        text = arg.text
        if arg.dynamic or k == script or "\n" in text:
            continue
        value = _NAMED_VALUE.match(text) or _GLUED_PATH.match(text)
        given = value.group(1) if value else "" if text.startswith("-") else text
        # `-v folder:/mounted` names the folder, `https://…` and `host:/path` none.
        path = given.split(":/", 1)[0]
        # From the starting directory, only a path that leaves it names another place.
        if path and (ctx.cwd != "." or _LEAVES.match(path)):
            places.append(_place_of(ctx.cwd, path))
    return places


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
    cwd = ctx.cwd
    for d in dirs:
        cwd = None if d.dynamic else _place_of(cwd, d.text)
    return replace(ctx, cwd=cwd)


def _moved(ctx: _Context, name: str, args: Sequence[Word]) -> _Context | None:
    """The context a `cd`, `pushd` or `popd` leaves; none for any other command."""
    cwd, stack = ctx.cwd, ctx.stack
    if name == "popd":
        if stack is None:
            return _Context(cwd, cwd)
        return _Context(stack.place, cwd, stack.below)
    if name not in ("cd", "pushd"):
        return None
    if name == "pushd":
        stack = _Stack(cwd, stack)
    first = next((k for k, a in enumerate(args) if not _CD_OPTION.match(a.text)), -1)
    target = at(args, first)
    if target is not None and target.text == "--":
        target = at(args, first + 1)
    if target is None:
        to: Place = "~" if name == "cd" else cwd
    elif target.dynamic:
        to = None
    elif name == "cd" and target.text == "-":
        to = ctx.previous
    else:
        to = _place_of(cwd, target.text)
    return _Context(to, cwd, stack)


def _simple_command(line: _Context, words: Sequence[Word], out: _Found) -> _Context:
    """Reads a simple command run in `line`: the places it writes or may change added to
    `out`, the context it leaves returned."""
    command = unwrap(words)
    head = at(words, command.head) if command else None
    if command is None or head is None:
        return line
    name = basename(head.text)
    args = words[command.head + 1 :]
    ctx = _moved_by(line, command.dirs)
    after = _moved(ctx, name, args)
    if after is not None:
        return line if command.dirs else after
    writes = _written(ctx, name, args)
    if writes is None:
        out.judged.extend(_reached(ctx, name, args))
    else:
        out.writes.extend(writes)
    return line


def _written(ctx: _Context, name: str, args: Sequence[Word]) -> list[Place] | None:
    """The places a command writes, none for one that only reads; None for a command no
    table knows."""

    def places_of(paths: Sequence[Word]) -> list[Place]:
        return [_place_of(ctx.cwd, p.text) for p in paths if not p.dynamic]

    if name == "git":
        return _git(ctx, args)
    project = _project_tool(ctx, name, args)
    if project is not None:
        return project
    paths = _path_command(name, args)
    if paths is None and name in ("sed", "perl"):
        paths = _in_place(name, args)
    if paths is not None:
        return places_of(paths)
    if name == "patch":
        files, options = _operands(args, _PATCH_VALUES)
        directory = options.get("-d") or options.get("--directory")
        if directory is not None and directory.dynamic:
            return []
        origin = _place_of(ctx.cwd, directory.text if directory else ".")
        file = files[0] if files else None
        if file is None:
            return [origin]
        return [] if file.dynamic else [_place_of(origin, file.text)]
    if _only_checks(name, args):
        return []
    formatted = _formatter(name, args)
    if formatted is not None:
        return places_of(formatted) if formatted else [ctx.cwd]
    if any(a.text in ("--fix", "--write") for a in args):
        return [ctx.cwd]
    if name not in _READERS:
        return None
    writing = _READERS[name]
    if writing and any(re.match(writing, a.text, re.ASCII) for a in args):
        return None
    return []


_COMPOUNDS = {
    "{": "}",
    "if": "fi",
    "for": "done",
    "select": "done",
    "while": "done",
    "until": "done",
    "case": "esac",
}
"""What each compound command ends with."""
_CLOSERS = frozenset(_COMPOUNDS.values())
_HEADED = frozenset(("for", "select"))
"""Loops whose first words are no command."""
_BEFORE_COMMAND = frozenset(("!", "then", "do", "else", "elif"))
_DESCRIPTOR = re.compile(r"(?:[0-9]+-?|-)\Z")
"""The word after `>&` when it names a descriptor (`2`, `2-`, `-`), not a file."""


@dataclass
class _Frame:
    """A command list being read: the whole line, a subshell or a compound command,
    `close` what ends it. Bash runs in a subshell each command of a pipeline of several
    and a list ended by `&`: the context goes back to the one `pipeline` or `list_`
    started in."""

    ctx: _Context
    close: str | None = None
    is_body: bool = False
    """The body of a `function`: defined, not run, it moves nothing after it."""
    list_: _Context = field(init=False)
    pipeline: _Context = field(init=False)
    is_piped: bool = False
    is_joined: bool = False
    """After `|`, `&&` or `||`: a newline goes on with the list."""
    is_pattern: bool = field(init=False)
    """Before the `)` of a `case` branch, where words are patterns."""

    def __post_init__(self) -> None:
        self.list_ = self.pipeline = self.ctx
        self.is_pattern = self.close == "esac"

    def separate(self, op: str) -> None:
        if op == "\n" and self.is_joined:
            return
        self.is_joined = op in ("|", "&&", "||")
        if op == "|" or self.is_piped:
            self.ctx = self.pipeline
        self.is_piped = op == "|"
        if self.is_piped:
            return
        if op == "&":
            self.ctx = self.list_
        self.pipeline = self.ctx
        if not self.is_joined:
            self.list_ = self.ctx
        if op == ";;":
            self.is_pattern = self.close == "esac"

    def end_pattern(self) -> None:
        self.ctx = self.pipeline = self.list_
        self.is_piped = self.is_joined = self.is_pattern = False


def _timed_compound(words: Sequence[Word], k: int) -> int | None:
    """The word after `time`, its options passed, when a compound command starts
    there."""
    while k < len(words) and words[k].text in ("-p", "--"):
        k += 1
    word = at(words, k)
    return k if word and (word.text in _COMPOUNDS or word.text == "!") else None


class _Walker:
    """Walks a command list, each subshell and compound command in a frame of its
    own."""

    def __init__(self, start: _Context, out: _Found) -> None:
        self.frame = _Frame(start)
        self.around: list[_Frame] = []
        self.subshells = 0
        self.out = out

    def enter(self, close: str, is_body: bool = False) -> None:
        self.around.append(self.frame)
        self.frame = _Frame(self.frame.ctx, close, is_body)

    def leave(self) -> _Frame:
        inner = self.frame
        self.frame = self.around.pop()
        return inner

    def close_parenthesis(self) -> None:
        if self.frame.close == "esac":
            self.frame.end_pattern()
        elif self.subshells:
            while self.leave().close != ")":
                pass
            self.subshells -= 1

    def operator(self, op: str) -> None:
        if op == ")":
            self.close_parenthesis()
        elif op != "(":
            self.frame.separate(op)
        elif not self.frame.is_pattern:
            self.frame.is_joined = False
            self.enter(")")
            self.subshells += 1

    def reserved(self, words: Sequence[Word]) -> tuple[int, _Context | None]:
        """Past the reserved words before a command, the compound commands they start
        or end entered or left; with it, the context the last one left started in."""
        outside: _Context | None = None
        is_body = False
        head = 0
        while head < len(words):
            word = words[head]
            text = word.text
            if word.dynamic:
                break
            if self.frame.is_pattern and text == "in":
                head += 1
                continue
            if self.frame.is_pattern and text != "esac":
                break
            close = _COMPOUNDS.get(text)
            if close is not None:
                self.enter(close, is_body)
                is_body = False
                if text in _HEADED:
                    return len(words), outside
                if text == "case":
                    head += 1
            elif text in _CLOSERS and text == self.frame.close:
                inner = self.leave()
                outside = self.frame.ctx
                if not inner.is_body:
                    self.frame.ctx = inner.ctx
            elif text == "function":
                is_body = True
                head += 1
            elif text == "time":
                timed = _timed_compound(words, head + 1)
                if timed is None:
                    break
                head = timed - 1
            elif text not in _BEFORE_COMMAND:
                break
            head += 1
        return len(words) if self.frame.is_pattern else head, outside

    def command(self, tokens: Sequence[Token], k: int) -> int:
        """Reads the command at `k`, up to the operator after it."""
        words: list[Word] = []
        files: list[tuple[str, Word]] = []
        subs: list[list[Token]] = []
        while k < len(tokens):
            token = tokens[k]
            if isinstance(token, Op):
                break
            k += 1
            if isinstance(token, Word):
                subs.extend(token.subs)
                words.append(token)
                continue
            target = tokens[k] if k < len(tokens) else None
            if isinstance(target, Word):
                k += 1
                subs.extend(target.subs)
                files.append((token.op, target))
        self.frame.is_joined = False
        head, outside = self.reserved(words)
        ctx = outside or self.frame.ctx
        for sub in subs:
            _walk(ctx, sub, self.out)
        for op, target in files:
            is_file = op in _WRITING_REDIRECTS or (
                op == ">&" and not _DESCRIPTOR.match(target.text)
            )
            if is_file and not target.dynamic and not target.text.startswith("/dev/"):
                self.out.writes.append(_place_of(ctx.cwd, target.text))
        self.frame.ctx = _simple_command(self.frame.ctx, words[head:], self.out)
        return k


def _walk(start: _Context, tokens: Sequence[Token], out: _Found) -> None:
    walker = _Walker(start, out)
    k = 0
    while k < len(tokens):
        token = tokens[k]
        if isinstance(token, Op):
            walker.operator(token.op)
            k += 1
        else:
            k = walker.command(tokens, k)


@dataclass
class Places:
    """The places a command line writes, and those only a model can tell whether it
    changes, as written; `.` is the starting directory."""

    writes: list[str]
    judged: list[str]


def _named(places: Sequence[Place]) -> list[str]:
    return list(dict.fromkeys(p for p in places if p is not None))


def bash_places(command: str) -> Places:
    out = _Found()
    # What was read before a failure still stands.
    with contextlib.suppress(Exception):
        _walk(_Context(".", None), lex(command, 0, False).tokens, out)
    return Places(_named(out.writes), _named(out.judged))
