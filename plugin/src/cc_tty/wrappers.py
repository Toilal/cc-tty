"""The command a simple command runs, past what stands before it: assignments, shell
keywords, and the programs running the command after them (`env`, `sudo`,
`timeout 60`, `uv run`…).

The twin of the mod's `hooks/wrappers.ts`: a change to one is made to the other.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace

from cc_tty.shell import Word


@dataclass(frozen=True)
class _Wrapper:
    valued: tuple[str, ...] = ()
    """Options taking a value."""
    attached: tuple[str, ...] = ()
    """Options whose value, when they have one, is the rest of the word: `xargs
    -iX`."""
    chdir: tuple[str, ...] = ()
    """Among the valued ones, those naming the directory the command runs in."""
    operands: int = 0
    """Words before the command that are no options: `timeout`'s duration."""
    subcommands: tuple[str, ...] | None = None
    """Subcommands the command comes after (`uv run`): without one, the program is the
    command itself (`uv sync`)."""
    inert: tuple[str, ...] = ()
    """Options under which nothing runs: `command -v`."""
    bounded: bool = False
    """Ends the command by itself."""


_UV_VALUED = (
    "-w",
    "--with",
    "--with-editable",
    "--with-requirements",
    "-p",
    "--python",
    "--index",
    "--default-index",
    "-i",
    "--index-url",
    "--extra-index-url",
    "-f",
    "--find-links",
    "-C",
    "--config-setting",
    "--config-file",
    "--cache-dir",
)

_WRAPPERS = {
    "env": _Wrapper(
        valued=("-u", "--unset", "-C", "--chdir", "-S", "--split-string"),
        chdir=("-C", "--chdir"),
    ),
    "sudo": _Wrapper(
        valued=(
            "-u",
            "--user",
            "-g",
            "--group",
            "-C",
            "--close-from",
            "-D",
            "--chdir",
            "-h",
            "--host",
            "-p",
            "--prompt",
            "-r",
            "--role",
            "-t",
            "--type",
            "-T",
            "--command-timeout",
            "-U",
            "--other-user",
        ),
        chdir=("-D", "--chdir"),
    ),
    "time": _Wrapper(valued=("-f", "--format", "-o", "--output")),
    "exec": _Wrapper(valued=("-a",)),
    "nohup": _Wrapper(),
    "command": _Wrapper(inert=("-v", "-V")),
    "builtin": _Wrapper(),
    "timeout": _Wrapper(
        valued=("-k", "--kill-after", "-s", "--signal"), operands=1, bounded=True
    ),
    "nice": _Wrapper(valued=("-n", "--adjustment")),
    "stdbuf": _Wrapper(valued=("-i", "--input", "-o", "--output", "-e", "--error")),
    "xargs": _Wrapper(
        valued=(
            "-I",
            "-n",
            "--max-args",
            "-P",
            "--max-procs",
            "-L",
            "-d",
            "--delimiter",
            "-a",
            "--arg-file",
            "-E",
            "-s",
            "--max-chars",
        ),
        attached=("-e", "-i", "-l"),
    ),
    "npx": _Wrapper(valued=("-p", "--package", "-c", "--call")),
    "bunx": _Wrapper(valued=("-p", "--package")),
    "uvx": _Wrapper(valued=("--from", *_UV_VALUED)),
    "uv": _Wrapper(
        subcommands=("run",),
        valued=(
            "--directory",
            "--project",
            "--package",
            "--env-file",
            "--extra",
            "--no-extra",
            "--group",
            "--only-group",
            "--no-group",
            *_UV_VALUED,
        ),
        chdir=("--directory",),
    ),
    "poetry": _Wrapper(
        subcommands=("run",),
        valued=("-C", "--directory", "-P", "--project"),
        chdir=("-C", "--directory"),
    ),
    "pnpm": _Wrapper(
        subcommands=("exec", "dlx"),
        valued=("-C", "--dir", "-F", "--filter", "--package"),
        chdir=("-C", "--dir"),
    ),
}

_KEYWORDS = frozenset(("!", "{", "then", "do", "else", "elif", "if", "while", "until"))
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=", re.ASCII)


def basename(path: str) -> str:
    return path.rstrip("/").split("/")[-1]


def at(seq: Sequence[Word], k: int) -> Word | None:
    """The word at `k`, none past either end."""
    return seq[k] if 0 <= k < len(seq) else None


@dataclass
class Options:
    names: list[str]
    value: Word | None = None
    takes_next: bool = False


def options_of(
    word: Word, valued: Sequence[str], attached: Sequence[str] = ()
) -> Options:
    """The options of a word starting with `-`, read as `getopt` does: a long one alone,
    with what follows its `=`; after a single dash, a letter each, up to the first that
    `valued` names, which takes the rest of the word as its `value`, or that `attached`
    names. `takes_next` when the last takes the next word."""
    text = word.text
    if text.startswith("--"):
        eq = text.find("=")
        if eq > 0:
            return Options([text[:eq]], replace(word, text=text[eq + 1 :]))
        return Options([text], takes_next=text in valued)
    names: list[str] = []
    for k in range(1, len(text)):
        name = f"-{text[k]}"
        names.append(name)
        if name in attached:
            break
        if name not in valued:
            continue
        rest = text[k + 1 :]
        # An expansion as the value leaves no text: `-C${dir}` reads `-C`.
        if not rest and not word.dynamic:
            return Options(names, takes_next=True)
        value = rest[1:] if rest.startswith("=") else rest
        return Options(names, replace(word, text=value))
    return Options(names)


def _past_options(
    words: Sequence[Word], k: int, wrapper: _Wrapper, dirs: list[Word]
) -> int | None:
    """Past a wrapper's options from `k`, the directories they name added to `dirs`;
    none under an option that runs nothing."""
    while k < len(words):
        word = words[k]
        text = word.text
        if text == "--":
            return k + 1
        if not text.startswith("-") or text == "-":
            return k
        options = options_of(word, wrapper.valued, wrapper.attached)
        if any(name in wrapper.inert for name in options.names):
            return None
        value = options.value
        if options.takes_next:
            k += 1
            value = at(words, k)
        if value is not None and options.names[-1] in wrapper.chdir:
            dirs.append(value)
        k += 1
    return k


@dataclass
class Unwrapped:
    """Where a simple command's program stands among its words, `dirs` the directories
    its wrappers move it to, in turn, `bounded` when one of them ends it."""

    head: int
    dirs: list[Word]
    bounded: bool


def unwrap(words: Sequence[Word]) -> Unwrapped | None:
    """The command the words run, past assignments, keywords and wrappers; none when
    there is none or the text does not name its program."""
    dirs: list[Word] = []
    bounded = False
    k = 0
    while True:
        word = at(words, k)
        if word is None:
            return None
        if _ASSIGNMENT.match(word.text) or (
            word.text in _KEYWORDS and not word.dynamic
        ):
            k += 1
            continue
        if word.dynamic:
            return None
        wrapper = _WRAPPERS.get(basename(word.text))
        if wrapper is None:
            return Unwrapped(k, dirs, bounded)
        named: list[Word] = []
        nxt = _past_options(words, k + 1, wrapper, named)
        if nxt is not None and wrapper.subcommands is not None:
            sub = at(words, nxt)
            if (sub.text if sub else "") not in wrapper.subcommands:
                return Unwrapped(k, dirs, bounded)
            nxt = _past_options(words, nxt + 1, wrapper, named)
        if nxt is None:
            return None
        dirs.extend(named)
        if wrapper.bounded:
            bounded = True
        k = nxt + wrapper.operands
