"""A Bash command line split into words and operators as the shell reads it, from its
text alone: quotes removed, heredoc bodies and comments dropped, substitutions kept
apart, those inside double quotes too.

The twin of the mod's `hooks/shell.ts`: a change to one is made to the other, its case
in `tests/fixtures/bash-targets.ts`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Union

_SPECIAL_PARAMETER = re.compile(r"[A-Za-z_0-9?@*#$!-]", re.ASCII)
_DIGITS = re.compile(r"[0-9]+\Z", re.ASCII)
_LEADING_TABS = re.compile(r"\A\t+")
_PLAIN = re.compile(r"[^\\'\"`$<>#; \t\r\n&|()]+")
_PLAIN_QUOTED = re.compile(r'[^"\\`$]+')
_REDIRECTS = ("<<<", "<<-", ">>", ">|", ">&", "<<", "<&", "<>")

MAX_NESTING = 32
"""Substitutions nested deeper are not read: the lexer never runs out of stack."""


_ESCAPED = {
    "a": "\a",
    "b": "\b",
    "e": "\x1b",
    "E": "\x1b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
    "\\": "\\",
    "'": "'",
    '"': '"',
    "?": "?",
}
_NUMBERED = re.compile(
    r"([0-7]{1,3})|x([0-9A-Fa-f]{1,2})|u([0-9A-Fa-f]{1,4})|U([0-9A-Fa-f]{1,8})"
)
_PLAIN_ANSI = re.compile(r"[^\\']+")
_PLAIN_BODY = re.compile(r"[^\\]+")
_REPLACEMENT = "\ufffd"


class _AnsiText:
    """The text of a `$'…'` word, built escape after escape: bytes make UTF-8
    characters, a NUL ends the text."""

    def __init__(self) -> None:
        self.parts: list[str] = []
        self.pending = bytearray()
        self.ended = False

    def add(self, value: str) -> None:
        if self.pending:
            try:
                decoded = self.pending.decode("utf-8")
            except UnicodeDecodeError:
                decoded = _REPLACEMENT
            self.pending.clear()
            self.add(decoded)
        if not self.ended:
            self.parts.append(value)

    def add_code(self, code: int) -> None:
        if code == 0:
            self.add("")
            self.ended = True
        elif code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
            self.add(_REPLACEMENT)
        else:
            self.add(chr(code))


def _ansi_end(src: str, start: int) -> int:
    """Where the quote closing a `$'…'` word stands: the first one no backslash
    escapes."""
    i = start
    while i < len(src) and src[i] != "'":
        plain = _PLAIN_ANSI.match(src, i)
        i = plain.end() if plain else i + 2
    return min(i, len(src))


def _ansi_text(body: str) -> str:
    """What a `$'…'` word holds, its escapes decoded."""
    text = _AnsiText()
    i = 0
    while i < len(body):
        plain = _PLAIN_BODY.match(body, i)
        if plain:
            text.add(plain.group())
            i = plain.end()
            continue
        nxt = body[i + 1 : i + 2]
        numbered = _NUMBERED.match(body, i + 1)
        if numbered:
            octal, hexa, short, long = numbered.groups()
            if octal or hexa:
                code = (int(octal, 8) if octal else int(hexa, 16)) & 0xFF
            else:
                code = int(short or long, 16)
            if (octal or hexa) and code > 0x7F:
                text.pending.append(code)
            else:
                text.add_code(code)
            i = numbered.end()
        elif nxt == "c" and i + 2 < len(body):
            control = body[i + 2]
            text.add_code(0x7F if control == "?" else ord(control) & 0x1F)
            i += 4 if control == "\\" and body[i + 3 : i + 4] == "\\" else 3
        else:
            text.add(_ESCAPED.get(nxt, f"\\{nxt}"))
            i += 2
    text.add("")
    return "".join(text.parts)


@dataclass
class Word:
    """A word as the shell would pass it, its quotes removed; `dynamic` when it holds
    an expansion (`$x`, a backtick, `$(…)`), whose value the text does not give.
    `subs`: the command lists of its substitutions, run in subshells."""

    text: str
    dynamic: bool = False
    subs: list[list[Token]] = field(default_factory=list)


@dataclass
class Op:
    """An operator; what ends a branch of a `case` (`;;`, `;&`, `;;&`) is `;;`."""

    op: str


@dataclass
class Redirect:
    op: str


Token = Union[Word, Op, Redirect]


@dataclass
class Lexed:
    tokens: list[Token]
    end: int


@dataclass
class _Heredoc:
    delimiter: str
    strip_tabs: bool


class _Lexer:
    def __init__(self, src: str, start: int, inside: bool, nesting: int) -> None:
        self.src = src
        self.i = start
        self.inside = inside
        self.nesting = nesting
        self.tokens: list[Token] = []
        self.chars: list[str] = []
        self.in_word = False
        self.quoted = False
        self.dynamic = False
        self.subs: list[list[Token]] = []
        self.depth = 0
        self.heredoc_next: bool | None = None
        self.heredocs: list[_Heredoc] = []

    def at(self, k: int) -> str:
        return self.src[k] if 0 <= k < len(self.src) else ""

    def flush(self) -> None:
        if not self.in_word:
            return
        if self.heredoc_next is not None:
            self.heredocs.append(_Heredoc("".join(self.chars), self.heredoc_next))
            self.heredoc_next = None
        self.tokens.append(Word("".join(self.chars), self.dynamic, self.subs))
        self.chars = []
        self.in_word = self.quoted = self.dynamic = False
        self.subs = []

    def op(self, value: str, length: int) -> None:
        self.flush()
        self.tokens.append(Op(value))
        self.i += length

    def skip_balanced(self, open_: str, close: str) -> None:
        """Past the parenthesis or brace closing the one at `i`."""
        level = 0
        src = self.src
        while self.i < len(src):
            c = src[self.i]
            if c == open_:
                level += 1
            elif c == close:
                level -= 1
                if level == 0:
                    break
            self.i += 1
        self.i += 1

    def substitution(self) -> None:
        """A `$(…)`, `<(…)` or `>(…)` from `i`."""
        self.in_word = self.dynamic = True
        self.i += 1
        if self.nesting >= MAX_NESTING:
            self.skip_balanced("(", ")")
            return
        inner = lex(self.src, self.i + 1, True, self.nesting + 1)
        self.subs.append(inner.tokens)
        self.i = inner.end + 1

    def backticks(self, in_quotes: bool) -> None:
        """A backtick substitution from `i`, its text read once its escapes are
        removed; `in_quotes`, a `\\"` is an escape too."""
        body: list[str] = []
        src = self.src
        self.i += 1
        while self.i < len(src) and src[self.i] != "`":
            escaped = self.at(self.i + 1) if src[self.i] == "\\" else ""
            if escaped != "" and (
                escaped in ("\\", "`", "$") or (in_quotes and escaped == '"')
            ):
                body.append(escaped)
                self.i += 1
            else:
                body.append(src[self.i])
            self.i += 1
        self.i += 1
        self.in_word = self.dynamic = True
        if self.nesting < MAX_NESTING:
            self.subs.append(lex("".join(body), 0, False, self.nesting + 1).tokens)

    def dollar(self) -> None:
        """A `$` at `i`: an expansion, or the character itself."""
        nxt = self.at(self.i + 1)
        self.in_word = True
        if nxt == "(" and self.at(self.i + 2) == "(":
            self.dynamic = True
            self.i += 1
            self.skip_balanced("(", ")")
        elif nxt == "(":
            self.substitution()
        elif nxt == "{":
            self.dynamic = True
            self.i += 1
            self.skip_balanced("{", "}")
        else:
            if nxt and _SPECIAL_PARAMETER.match(nxt):
                self.dynamic = True
            self.chars.append("$")
            self.i += 1

    def skip_heredocs(self) -> None:
        heredocs, self.heredocs = self.heredocs, []
        src = self.src
        for heredoc in heredocs:
            while self.i < len(src):
                eol = src.find("\n", self.i)
                line_end = len(src) if eol < 0 else eol
                line = src[self.i : line_end]
                self.i = line_end + 1
                if heredoc.strip_tabs:
                    line = _LEADING_TABS.sub("", line, count=1)
                if line == heredoc.delimiter:
                    break

    def run(self) -> Lexed:
        src = self.src
        while self.i < len(src):
            i = self.i
            c = src[i]
            nxt = self.at(i + 1)
            if c == "\\":
                if nxt == "\n":
                    self.i += 2
                else:
                    self.chars.append(nxt)
                    self.in_word = True
                    self.i += 2
            elif c == "'":
                close = src.find("'", i + 1)
                end = len(src) if close < 0 else close
                self.chars.append(src[i + 1 : end])
                self.in_word = self.quoted = True
                self.i = end + 1
            elif c == '"':
                self.in_word = self.quoted = True
                self.i += 1
                while self.i < len(src) and src[self.i] != '"':
                    d = src[self.i]
                    if d == "\\" and self.at(self.i + 1) == "\n":
                        self.i += 2
                    elif (
                        d == "\\"
                        and self.at(self.i + 1)
                        and self.at(self.i + 1) in '"\\$`'
                    ):
                        self.chars.append(src[self.i + 1])
                        self.i += 2
                    elif d == "`":
                        self.backticks(True)
                    elif d == "$":
                        self.dollar()
                    else:
                        run = _PLAIN_QUOTED.match(src, self.i)
                        text = run.group() if run else d
                        self.chars.append(text)
                        self.i += len(text)
                self.i += 1
            elif c == "`":
                self.backticks(False)
            elif c == "$":
                if nxt == "'":
                    end = _ansi_end(src, i + 2)
                    self.chars.append(_ansi_text(src[i + 2 : end]))
                    self.in_word = self.quoted = True
                    self.i = end + 1
                elif nxt == '"':
                    self.in_word = True
                    self.i += 1
                else:
                    self.dollar()
            elif c in "<>" and nxt == "(":
                self.substitution()
            elif c == "#" and not self.in_word:
                while self.i < len(src) and src[self.i] != "\n":
                    self.i += 1
            elif c in " \t\r":
                self.flush()
                self.i += 1
            elif c == "\n":
                self.op("\n", 1)
                self.skip_heredocs()
            elif c == ";":
                branch_end = next(
                    (o for o in (";;&", ";;", ";&") if src.startswith(o, i)), None
                )
                self.op(";;" if branch_end else ";", len(branch_end or ";"))
            elif c == "&":
                if nxt == "&":
                    self.op("&&", 2)
                elif nxt == ">":
                    self.flush()
                    value = "&>>" if self.at(i + 2) == ">" else "&>"
                    self.tokens.append(Redirect(value))
                    self.i += len(value)
                else:
                    self.op("&", 1)
            elif c == "|":
                self.op(
                    "||" if nxt == "|" else "|", 2 if nxt in ("|", "&") and nxt else 1
                )
            elif c == "(":
                self.depth += 1
                self.op("(", 1)
            elif c == ")":
                if self.inside and self.depth == 0:
                    self.flush()
                    return Lexed(self.tokens, i)
                self.depth -= 1
                self.op(")", 1)
            elif c in "<>":
                # `2>file`: the digits name a descriptor, not a word.
                if (
                    self.in_word
                    and not self.quoted
                    and not self.dynamic
                    and _DIGITS.match("".join(self.chars))
                ):
                    self.chars = []
                    self.in_word = False
                self.flush()
                value = next((o for o in _REDIRECTS if src.startswith(o, i)), c)
                if value in ("<<", "<<-"):
                    self.heredoc_next = value == "<<-"
                self.tokens.append(Redirect("<<" if value == "<<-" else value))
                self.i += len(value)
            else:
                run = _PLAIN.match(src, i)
                text = run.group() if run else c
                self.chars.append(text)
                self.in_word = True
                self.i += len(text)
        self.flush()
        return Lexed(self.tokens, len(src))


def lex(src: str, start: int, inside: bool, nesting: int = 0) -> Lexed:
    """Splits `src` from `start` into words and operators, up to its end or, `inside` a
    substitution, the `)` that closes it; `nesting` counts the substitutions around."""
    return _Lexer(src, start, inside, nesting).run()
