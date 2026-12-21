"""What Codex writes in its tab's title, to tell its tab from the others'."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass

DEFAULT = ("activity", "thread-name", "project")
NAMES = frozenset({"thread-name", "thread-title", "thread"})
_PROJECTS = frozenset({"project", "project-name"})
_SIGNS = frozenset({"activity", "spinner"})
_SEPARATOR = " | "
NAME_LENGTH = 48
PROJECT_LENGTH = 24
# The bell is Ghostty's, the spinner a working Codex's. Claude Code always shows a
# sign, and never one of these.
_SIGN = re.compile(
    r"^(?:🔔 )?(?:[⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏] |\[ [!.] \] Action Required(?: \| | |$))?"
)
_OTHER_SIGN = re.compile(r"^[^\w\s] ")


@dataclass(frozen=True)
class Title:
    parts: tuple[str, ...]
    # Nothing else can stand in the title beside `parts`.
    whole: bool

    def matches(self, shown: str) -> bool:
        if not self.parts:
            return False
        text = _SIGN.sub("", shown, count=1).strip()
        # A conversation can be named after its project: `api | api`.
        found = Counter(text.split(_SEPARATOR))
        if self.whole:
            return found == Counter(self.parts)
        return not _OTHER_SIGN.match(text) and not Counter(self.parts) - found


def expected(items: Collection[str] | None, name: str | None, project: str) -> Title:
    """The title of a tab whose configuration lists `items` (None for Codex's own),
    `name` being its conversation's, None when it has none or it is not known."""
    items = frozenset(DEFAULT if items is None else items)
    parts: list[str] = []
    shows_name = not NAMES.isdisjoint(items)
    if shows_name and name:
        parts += _cut(name, NAME_LENGTH)
    if not _PROJECTS.isdisjoint(items):
        parts += _cut(project, PROJECT_LENGTH)
    known = items <= NAMES | _PROJECTS | _SIGNS
    return Title(tuple(parts), whole=known and bool(name or not shows_name))


def _cut(text: str, length: int) -> list[str]:
    cut = text if len(text) <= length else text[: length - 3] + "..."
    return cut.split(_SEPARATOR)
