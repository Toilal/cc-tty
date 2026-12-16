"""The reference pages cover what the code offers."""

from __future__ import annotations

import argparse
import ast
import json
import re
from pathlib import Path

import pytest

from cc_tty.cli import WAITING_ACTIONS, build_parser

ROOT = Path(__file__).parent.parent
PLUGIN = ROOT / "plugin"
CONFIGURATION = (ROOT / "docs" / "configuration.md").read_text()
CLI = (ROOT / "docs" / "cli.md").read_text()
USER_CONFIG = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())[
    "userConfig"
]


def _subcommands() -> argparse._SubParsersAction[argparse.ArgumentParser]:
    return next(
        a for a in build_parser()._actions if isinstance(a, argparse._SubParsersAction)
    )


def _commands() -> dict[str, argparse.ArgumentParser]:
    return dict(_subcommands().choices)


def _internal_commands() -> set[str]:
    """The commands `cc-tty --help` leaves out of its list."""
    sub = _subcommands()
    return set(sub.choices) - {listed.dest for listed in sub._choices_actions}


def _logical_lines(text: str) -> list[str]:
    """Lines, a shell line continued with a backslash joined to the next."""
    return re.sub(r"\\\n", " ", text).splitlines()


USERS, INTERNAL = CLI.split("\n## Internal\n", 1)


def _documents(command: str, word: str) -> bool:
    return any(
        (f"cc-tty {command} " in line or f"`{command} " in line)
        and re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", line)
        for line in _logical_lines(CLI)
    )


@pytest.mark.parametrize("name", sorted(USER_CONFIG))
def test_every_plugin_option_is_in_the_configuration_page(name: str) -> None:
    option = USER_CONFIG[name]
    row = next(
        (
            line
            for line in CONFIGURATION.splitlines()
            if line.startswith(f"| `{name}` |")
        ),
        None,
    )
    assert row is not None, f"no row for {name}"
    values_cell = row.split("|")[2]
    default = option["default"]
    default_text = str(default).lower() if isinstance(default, bool) else str(default)
    values = re.findall(r"`([^`]+)`", values_cell)
    assert values[0] == default_text, f"{name}: default first"
    for value in option.get("options", []):
        assert value in values, f"{name}: {value}"


def test_every_environment_variable_is_in_the_configuration_page() -> None:
    found = {
        name
        for path in (PLUGIN / "src").rglob("*.py")
        for name in re.findall(r"CC_TTY_[A-Z_]+", path.read_text())
    }

    assert found
    assert sorted(n for n in found if f"`{n}`" not in CONFIGURATION) == []


def test_every_command_is_with_the_user_s_or_in_the_internal_section() -> None:
    internal = _internal_commands()
    missing = [
        name
        for name in _commands()
        if (
            f"\n- `{name}`" not in INTERNAL
            if name in internal
            else f"cc-tty {name}" not in USERS
        )
    ]

    assert internal
    assert missing == []


def test_every_waiting_action_is_with_the_user_s_or_in_the_internal_section() -> None:
    action = _commands()["waiting"]._actions[1]
    assert action.dest == "action"
    assert action.choices is not None
    missing = [
        choice
        for choice in action.choices
        if (
            f"cc-tty waiting {choice}" not in USERS
            if choice in WAITING_ACTIONS
            else f"`waiting {choice}" not in INTERNAL
        )
    ]

    assert set(WAITING_ACTIONS) < set(action.choices)
    assert missing == []


def test_every_option_of_the_commands_meant_for_users_is_in_the_cli_reference() -> None:
    internal = _internal_commands()
    missing = []
    for name, parser in _commands().items():
        if name in internal:
            continue
        for action in parser._actions:
            for option in action.option_strings:
                if option.startswith("--") and option != "--help":
                    if not _documents(name, option):
                        missing.append(f"{name} {option}")
            if not action.option_strings and action.choices:
                missing += [
                    f"{name} {choice}"
                    for choice in action.choices
                    if not _documents(name, str(choice))
                ]

    assert missing == []


REPOSITORY_LINK = re.compile(
    r"https://github\.com/Toilal/cc-tty/blob/([^/]+)/([^)\s#\"]+)"
)
RELATIVE_LINK = re.compile(r"\]\((?!https?:|mailto:|#)([^)\s#]+)(?:#([^)\s]+))?\)")


def _anchors(page: Path) -> set[str]:
    """The anchors GitHub gives the page's headings."""
    return {
        re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")
        for heading in re.findall(r"^#+ (.+)$", page.read_text(), re.MULTILINE)
    }


@pytest.mark.parametrize("readme", ["README.md", "plugin/README.md"])
def test_the_readme_links_the_repository_files_on_main(readme: str) -> None:
    links = REPOSITORY_LINK.findall((ROOT / readme).read_text())

    assert links
    assert [ref for ref, _ in links if ref != "main"] == []
    assert [path for _, path in links if not (ROOT / path).exists()] == []


def test_the_plugin_readme_names_the_first_prompt_among_what_is_stored() -> None:
    readme = " ".join((PLUGIN / "README.md").read_text().split())
    stored = readme.split("**What it stores:**", 1)[1].split("**What it runs:**")[0]

    assert "the first prompt of a Claude tab" in stored
    assert "The launcher clears the Codex prompt before starting Codex" in stored


@pytest.mark.parametrize(
    "page", sorted((ROOT / "docs").glob("*.md")), ids=lambda page: page.name
)
def test_every_relative_link_of_the_docs_resolves(page: Path) -> None:
    broken = []
    for target, anchor in RELATIVE_LINK.findall(page.read_text()):
        linked = (page.parent / target).resolve()
        if not linked.exists():
            broken.append(target)
        elif anchor and linked.suffix == ".md" and anchor not in _anchors(linked):
            broken.append(f"{target}#{anchor}")

    assert broken == []


TROUBLESHOOTING = (ROOT / "docs" / "troubleshooting.md").read_text()
CODE_SPAN = re.compile(r"(`+)(.+?)\1")


def _source_text() -> str:
    """Every Python source of the CLI, adjacent string literals joined, so that a
    message split over two lines reads whole."""
    paths = [
        *(PLUGIN / "src").rglob("*.py"),
        PLUGIN / "scripts" / "cc-tty",
    ]
    text = "\n".join(path.read_text() for path in paths)
    return re.sub(r"\"\s*\n\s*f?\"", "", text)


def _quoted_in_tables(section: str, columns: int) -> list[str]:
    body = TROUBLESHOOTING.split(f"\n## {section}\n", 1)[1].split("\n## ", 1)[0]
    rows = [line for line in body.splitlines() if line.startswith("| ")][2:]
    return [
        span.group(2).strip()
        for row in rows
        for cell in row.split(" | ")[:columns]
        for span in CODE_SPAN.finditer(cell)
    ]


@pytest.mark.parametrize(
    ("section", "columns"), [("What `doctor` reports", 2), ("Error messages", 1)]
)
def test_every_message_the_troubleshooting_page_quotes_is_in_the_source(
    section: str, columns: int
) -> None:
    source = _source_text()
    quoted = _quoted_in_tables(section, columns)
    missing = [
        message
        for message in quoted
        if any(
            fragment.strip() and fragment.strip() not in source
            for fragment in message.split("…")
        )
    ]

    assert quoted
    assert missing == []


def _label(node: ast.expr, labels: dict[str, str]) -> str:
    if isinstance(node, ast.Constant):
        return str(node.value)
    if isinstance(node, ast.Name):
        return labels[node.id]
    assert isinstance(node, ast.JoinedStr)
    return "".join(
        str(part.value) if isinstance(part, ast.Constant) else "…"
        for part in node.values
    )


def _doctor_problem_labels() -> set[str]:
    """The labels of the checks `doctor` may report as `warn` or `FAIL`."""
    tree = ast.parse((ROOT / "plugin/src/cc_tty/commands/doctor.py").read_text())
    found = set()
    for function in ast.walk(tree):
        if not isinstance(function, ast.FunctionDef):
            continue
        labels = {
            target.id: str(node.value.value)
            for node in ast.walk(function)
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
            for target in node.targets
            if isinstance(target, ast.Name)
        }
        for call in ast.walk(function):
            if (
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Name)
                and call.func.id == "Check"
                and len(call.args) >= 2
                and ast.unparse(call.args[0]) != "OK"
            ):
                found.add(_label(call.args[1], labels))
    return found


def test_every_problem_doctor_reports_has_a_row_in_troubleshooting() -> None:
    body = TROUBLESHOOTING.split("\n## What `doctor` reports\n", 1)[1]
    rows = {
        span.group(2)
        for line in body.split("\n## ", 1)[0].splitlines()
        if line.startswith("| `") and (span := CODE_SPAN.match(line[2:]))
    }
    labels = _doctor_problem_labels()

    assert "watcher" in labels
    assert sorted(labels - rows) == []


CONTRIBUTING = (ROOT / ".claude" / "CLAUDE.md").read_text()
NAMED_FILE = re.compile(r"`([\w./-]+\.(?:py|ts|md|yml|sh|toml))`")
SKIPPED_DIRS = {".git", ".venv", "node_modules", ".claude", "__pycache__"}


def _repository_files() -> list[str]:
    return [
        path.relative_to(ROOT).as_posix()
        for path in ROOT.rglob("*")
        if path.is_file() and not SKIPPED_DIRS & set(path.relative_to(ROOT).parts)
    ]


def _named(path: str) -> bool:
    return f"`{path}`" in CONTRIBUTING or f"`{path.rsplit('/', 1)[-1]}`" in CONTRIBUTING


def test_every_file_the_contributor_guide_names_exists() -> None:
    files = _repository_files()
    missing = [
        name
        for name in NAMED_FILE.findall(CONTRIBUTING)
        if name not in files and not any(f.endswith(f"/{name}") for f in files)
    ]

    assert missing == []


def test_the_contributor_guide_names_every_module_of_the_cli_and_the_mod() -> None:
    handlers = {
        parser.get_default("handler").partition(":")[0].rsplit(".", 1)[-1]
        for parser in _commands().values()
    }
    package = PLUGIN / "src" / "cc_tty"
    modules = [
        path.relative_to(package).as_posix()
        for path in package.rglob("*.py")
        if path.name not in ("__init__.py", "__main__.py")
        and not (path.parent.name == "commands" and path.stem in handlers)
    ]
    modules += [f"hooks/{path.name}" for path in (PLUGIN / "hooks").glob("*.ts")]

    assert [module for module in modules if not _named(module)] == []
