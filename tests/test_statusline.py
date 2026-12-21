from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest

from cc_tty import codex, locks, shared_codex
from cc_tty.commands import doctor
from cc_tty.commands import statusline as band
from cc_tty.waiting import roster

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugin"


def entry(name, state="", since=0):
    return {
        "session": "codex_" + str(uuid4()),
        "name": name,
        "state": state,
        "since": since,
        "queued": True,
    }


@pytest.fixture
def watching(monkeypatch) -> None:
    monkeypatch.setattr(band.watcher, "is_watching", lambda: True)


@pytest.fixture
def sample(isolated_home, watching):
    entries = [
        entry("api", "waiting"),
        entry("web", "working"),
        entry("docs", "done"),
    ]
    entries[0]["session"] = "claude-api"
    snapshot = {
        "thread": {
            "id": entries[1]["session"][6:],
            "workspace": {"cwd": "/src/web"},
            "model": {"display_name": "Model", "reasoning_level": "high"},
            "usage": {"context": {"used_percentage": 30}},
        },
        "config": {
            "statusline_items": [
                "model-with-reasoning",
                "context-remaining",
                "current-dir",
                "git-branch",
            ]
        },
        "account": {"email": "secret"},
    }
    path = roster.roster_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(entries))
    return snapshot, entries, path


def flatten(tree):
    return (
        tree
        if isinstance(tree, str)
        else "".join(map(flatten, tree.get("children", [])))
    )


def test_rows_and_switch(sample):
    snap, entries, path = sample
    tree = band.render(snap, 120)
    assert tree["type"] == "col"
    top, bottom = tree["children"]
    assert flatten(top) == "Model high · 70% left◀ api  web  docs ▶"
    assert flatten(bottom) == "/src/web2 sessions working  ? api  ⭘●◌"
    for row in (top, bottom):
        assert row["children"][1] == {"type": "spacer"}
    snap["thread"]["id"] = entries[2]["session"][6:]
    assert "◀ web  docs  api ▶" in flatten(band.render(snap, 120))
    snap["thread"]["workspace"]["cwd"] = "/src/docs"
    entries.pop()
    path.write_text(json.dumps(entries))
    assert flatten(band.render(snap, 120)).endswith("●⭘⭘")


def test_narrow_and_queue(sample):
    snap, entries, path = sample
    entries[0]["name"] = "A" * 60
    entries[2]["name"] = "B" * 60
    entries.extend(
        entry(name, "waiting", since)
        for since, name in [(4, "four"), (2, "two"), (3, "three")]
    )
    path.write_text(json.dumps(entries))
    wide = band.render(snap, 120)
    assert "two, three +1" in flatten(wide)
    narrow = band.render(snap, 60)
    assert len(narrow["children"]) == 2
    assert all(band.width(flatten(r)) <= 54 for r in narrow["children"])
    assert "web" in flatten(narrow)
    assert "? 4" in flatten(narrow)


def test_dots(sample):
    snap, entries, path = sample
    entries.extend(entry(str(i)) for i in range(17))
    path.write_text(json.dumps(entries))
    dots = band.render(snap, 120)["children"][1]["children"][-1]["children"][-20:]
    assert [n["props"]["color"] for n in dots[:3]] == ["#ff9900", "red", "green"]
    assert flatten(dots[1]) == "●"
    entries.append(entry("extra"))
    path.write_text(json.dumps(entries))
    assert flatten(band.render(snap, 120)).endswith("2/21")


@pytest.mark.parametrize("data", [None, "{", "[]", "[{}]", "alone"])
def test_invalid_or_alone_recovers(sample, data):
    snap, entries, path = sample
    path.unlink()
    if data:
        path.write_text(json.dumps(entries[1:2]) if data == "alone" else data)
    assert flatten(band.render(snap, 120)) == "Model high · 70% left · /src/web"
    path.write_text(json.dumps(entries))
    assert "◀ api" in flatten(band.render(snap, 120))


def test_pending(sample):
    snap, entries, path = sample
    pending = path.with_name("pending.json")
    pending.write_text(
        json.dumps(
            {
                "deadline": time.time() + 5,
                "from_session": entries[1]["session"],
                "to_session": entries[0]["session"],
                "to_name": "api",
            }
        )
    )
    assert "→ api" in flatten(band.render(snap, 120))
    pending.unlink()
    assert "→" not in flatten(band.render(snap, 120))


def test_diagnostics(sample, monkeypatch):
    monkeypatch.setattr(doctor.shutil, "which", lambda _: "codex")
    home = codex.home()
    cached = home / "plugins/cache/cc-tty/cc-tty/1/.codex-plugin"
    cached.mkdir(parents=True)
    manifest = (PLUGIN / ".codex-plugin/hooks.json").read_text()
    (cached / "hooks.json").write_text(manifest)
    monkeypatch.setattr(
        doctor,
        "_run",
        lambda _: json.dumps(
            {
                "installed": [
                    {"pluginId": "cc-tty@cc-tty", "enabled": True, "version": "1"}
                ]
            }
        ),
    )
    assert len(doctor._codex()) == 8
    assert all(c.status == doctor.OK for c in doctor._codex())
    assert "unknown" in doctor._codex()[0].detail
    manual = home / "hooks.json"
    unrelated = {"type": "command", "command": "other"}
    manual.write_text(
        json.dumps(
            {
                "hooks": {
                    "Stop": [
                        {
                            "hooks": [
                                unrelated,
                                {"type": "command", "command": "cc-tty hook codex"},
                            ]
                        }
                    ]
                }
            }
        )
    )
    assert any("duplicate" in c.detail for c in doctor._codex())
    manual.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [unrelated]}]}}))
    assert all(c.status == doctor.OK for c in doctor._codex())
    monkeypatch.setattr(doctor, "_run", lambda _: '{"installed":[]}')
    assert any("missing" in c.detail for c in doctor._codex())
    monkeypatch.setattr(doctor, "_run", lambda _: None)
    assert "unknown" in doctor._codex()[0].detail


@pytest.mark.spawns
def test_provider_stdio(sample, tmp_path):
    snap, _, path = sample
    original = path.read_bytes()
    requests = [
        ("initialize", {}),
        ("tools/list", {}),
        (
            "resources/read",
            {"uri": band.URI, "_meta": {"com.openai/codex-statusline-state": snap}},
        ),
    ]
    data = "".join(
        json.dumps({"id": i, "method": m, "params": p}) + "\n"
        for i, (m, p) in enumerate(requests)
    )
    # A watcher started by the provider would follow the machine's real tabs.
    with band.watcher._watch_lock():
        result = subprocess.run(
            [sys.executable, str(PLUGIN / "scripts/cc-tty"), "statusline"],
            input=data,
            text=True,
            cwd=tmp_path,
            capture_output=True,
            check=True,
        )
    assert "secret" not in result.stdout + result.stderr
    replies = [json.loads(line)["result"] for line in result.stdout.splitlines()]
    assert replies[1]["tools"] == [band.TOOL]
    assert "web" in replies[2]["contents"][0]["text"]
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    ("matcher", "manual", "expected"),
    [
        ("Bash", "cc-tty hook codex", "duplicate"),
        (".*", "cc-tty hook codex", "duplicate"),
        ("Bash", "other", "configured"),
        ("B.sh", "cc-tty hook codex", "unverified"),
    ],
)
def test_filtered_overlap(sample, monkeypatch, matcher, manual, expected):
    """Only prove uniqueness when every registration is accounted for."""
    monkeypatch.setattr(doctor.shutil, "which", lambda _: "codex")
    home = codex.home()
    home.mkdir(exist_ok=True)
    plugin = json.loads((PLUGIN / ".codex-plugin/hooks.json").read_text())["hooks"]
    monkeypatch.setattr(doctor, "_plugin_hooks", lambda: plugin)
    event = {"matcher": matcher, "hooks": [{"type": "command", "command": manual}]}
    (home / "hooks.json").write_text(json.dumps({"hooks": {"PostToolUse": [event]}}))
    [check] = [c for c in doctor._codex() if c.label.endswith("PostToolUse")]
    assert expected in check.detail


@pytest.mark.parametrize("names", [("api", "api"), ("api", None), ("api", "web")])
def test_skill_focus_id(names, monkeypatch, isolated_home, capsys):
    """Select by full session ID whether names are distinct, absent or shared."""
    from types import SimpleNamespace

    from cc_tty import sessions, terminals
    from cc_tty.cli import main

    skill = (PLUGIN / "codex-skills/sessions/SKILL.md").read_text()
    targets = []
    pool = [
        sessions.Session(
            session_id="codex_" + str(uuid4()),
            name=name,
            pid=i + 300,
            cwd="/api",
            account=None,
            config_dir=None,
            repo=None,
            terminal_id=str(i),
            in_supported_terminal=True,
            agent="codex",
        )
        for i, name in enumerate(names)
    ]
    monkeypatch.setattr(sessions, "live", lambda **kwargs: pool)
    monkeypatch.setattr(
        terminals,
        "backend",
        lambda: SimpleNamespace(focus=lambda s: targets.append(s.terminal_id) or True),
    )
    assert "ps --json" in skill
    assert main(["ps", "--json"]) == 0
    chosen = json.loads(capsys.readouterr().out)[1]
    from dataclasses import replace

    command = "focus-id"
    pid = str(chosen["pid"])
    key = chosen["session_id"]
    assert main([command, key, pid]) == 0
    pool[0] = replace(pool[0], name=key)
    assert main([command, key, pid]) == 0
    assert targets == ["1", "1"]
    pool.pop()
    assert main([command, key, pid]) == 1
    assert main([command, pool[0].session_id[:15], str(pool[0].pid)]) == 1
    pool.append(pool[0])
    assert main([command, pool[0].session_id, str(pool[0].pid)]) == 1
    assert targets == ["1", "1"]
    assert "focus-id SESSION_ID PID" in skill


@pytest.mark.parametrize(
    ("columns", "current", "target"),
    [(40, "x" * 30, "api"), (40, "api", "y" * 50), (120, "api", "docs")],
)
def test_countdown_budget(sample, monkeypatch, columns, current, target):
    """Reserve time and target before truncating current or neighbouring names."""
    snap, entries, path = sample
    entries[1]["name"] = current
    entries[0]["name"] = target
    path.write_text(json.dumps(entries))
    monkeypatch.setattr(band.time, "time", lambda: 10)
    path.with_name("pending.json").write_text(
        json.dumps(
            {
                "deadline": 15,
                "from_session": entries[1]["session"],
                "to_session": entries[0]["session"],
                "to_name": target,
            }
        )
    )
    top = flatten(band.render(snap, columns)["children"][0])
    assert current[:3] in top
    assert target[:3] in top
    assert " 5s" in top
    assert band.width(top) <= columns - 6


@pytest.mark.parametrize(
    "name",
    [
        "\033[31mapi\033[0m",
        "\033]0;title\007api",
        "\x9b1mapi\x9b0m",
        "\033]8;;url\033\\api\033]8;;\033\\",
        "\0337api\0338",
        "\033[3\0001mapi\033[0m",
        "\033[3\1771mapi\033[0m",
        "\033[31\033[0mapi",
        "\033(Bapi",
        "\033Pfoo\033\\api",
        "\033Xfoo\033\\api",
        "\033^foo\033\\api",
        "\033_foo\033\\api",
        "\x90foo\x9capi",
        "api\033[31",
        "api\033]unfinished",
        "api",
    ],
)
def test_escape_sequences(name):
    assert band.clean(name) == "api"


@pytest.mark.parametrize(
    ("pids", "expected"),
    [
        ([101], 0),
        ([101, 101], 0),
        ([101, 102], 0),
        ([102, 101], 0),
        ([102], 1),
        ([], 1),
    ],
)
def test_focus_owners(isolated_home, monkeypatch, capsys, pids, expected):
    """Match the selected ID and PID before deduplicating by conversation."""
    from types import SimpleNamespace

    from cc_tty import claude, terminals
    from cc_tty.cli import main

    key = str(uuid4())
    owners = [101, 102]

    def live(_dirs):
        return [
            claude.LiveSession(
                key, pid, "/api" if pid == 101 else "/service", None, "interactive"
            )
            for pid in owners
        ]

    monkeypatch.setattr(claude, "live_sessions", live)
    targets = []
    monkeypatch.setattr(
        terminals,
        "backend",
        lambda: SimpleNamespace(focus=lambda s: targets.append(s.pid) or True),
    )
    assert main(["ps", "--json"]) == 0
    [chosen] = json.loads(capsys.readouterr().out)
    assert chosen["pid"] == 101
    owners[:] = pids
    selection = ["focus-id", chosen["session_id"], str(chosen["pid"])]
    assert main(selection) == expected
    assert targets == ([] if expected else [101])


def shared_read(thread):
    params = {
        "uri": band.URI,
        "_meta": {
            "com.openai/codex-statusline-state": {
                "account": {"email": "private"},
                "thread": thread,
                "config": {"statusline_items": ["current-dir"]},
            }
        },
    }
    return json.loads(band.respond("resources/read", params)["contents"][0]["text"])


@pytest.fixture
def shared(monkeypatch, isolated_home):
    monkeypatch.setattr(
        band.procs,
        "_codex_parent",
        lambda: (123, "server", ["app-server", "--listen", "unix://"]),
    )

    def alive(pid, start):
        parent = band.procs._codex_parent()
        return (parent[:2] if parent else (123, "server")) == (pid, start)

    monkeypatch.setattr(band.procs, "is_alive", alive)
    monkeypatch.setenv("CODEX_HOME", str(isolated_home / "shared"))
    return [
        {
            "id": f"00000000-0000-4000-8000-{i:012}",
            "workspace": {"cwd": "/private/" + name},
        }
        for i, name in enumerate(("alpha", "beta"), 1)
    ]


def test_shared_pair_and_expiry(shared, monkeypatch):
    a, b = shared
    clock = [100.0]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    assert shared_read(a)["type"] == "row"
    for current, other, dots in [(b, "alpha", "○●"), (a, "beta", "●○")]:
        top, bottom = shared_read(current)["children"]
        assert flatten(top).count(other) == 1
        assert flatten(bottom) == dots
    files = list(
        band.shared_codex.index(codex.home(), band.procs.codex_server()).glob("*.json")
    )
    assert len(files) == 2
    assert all("private" not in path.read_text() for path in files)
    assert codex.live() == []
    clock[0] += 9
    assert shared_read(a)["type"] == "col"
    clock[0] += 1
    assert shared_read(a)["type"] == "row"
    assert shared_read(b)["type"] == "col"


def test_shared_turns(shared, monkeypatch):
    a, b = shared

    def send(event, turn, **kwargs):
        codex.record(
            dict(session_id=a["id"], hook_event_name=event, turn_id=turn, **kwargs)
        )

    send("UserPromptSubmit", "first")
    assert shared_read(b)["type"] == "row"
    shared_read(a)
    for event, turn, expected in [
        ("PermissionRequest", "first", "waiting"),
        ("Stop", "first", "done"),
        ("PostToolUse", "first", "working"),
        ("PermissionRequest", "first", "waiting"),
        ("PostToolUse", "first", "working"),
        ("UserPromptSubmit", "second", "working"),
        ("Stop", "first", "working"),
        ("PermissionRequest", "first", "working"),
        ("PermissionRequest", "second", "waiting"),
        ("UserPromptSubmit", "first", "waiting"),
    ]:
        send(event, turn)
        send("Stop", "second", agent_id="child")
        assert {
            row["session"]: row["state"]
            for row in band.shared_codex.presence(codex.home(), None)
        } == {"codex_" + a["id"]: expected, "codex_" + b["id"]: ""}
    send("UserPromptSubmit", "third")
    assert {
        row["session"]: row["state"]
        for row in band.shared_codex.presence(codex.home(), None)
    }["codex_" + a["id"]] == "working"
    monkeypatch.setenv("CODEX_HOME", str(codex.home() / "other"))
    assert shared_read(b)["type"] == "row"


def test_shared_mixed(sample, shared, monkeypatch):
    snap, _, _ = sample
    a, b = shared
    a["id"] = snap["thread"]["id"]
    assert flatten(shared_read(a)).endswith("⭘●◌")
    assert flatten(shared_read(b)).endswith("●⭘⭘◌")
    monkeypatch.setattr(band.procs, "_codex_parent", lambda: None)
    assert flatten(shared_read(a)).endswith("⭘●◌")
    with monkeypatch.context() as patch:
        patch.setattr(band.watcher, "is_watching", lambda: False)
        assert flatten(shared_read(a)).endswith("○●")

    def failed(*args):
        raise OSError

    monkeypatch.setattr(band.shared_codex, "presence", failed)
    assert flatten(shared_read(a)).endswith("⭘●◌")


@pytest.mark.parametrize(
    ("tabs", "names", "dots"),
    [
        (["api2"], "◀ claude  api2  web ▶", "⭘●◌"),
        (["api2", "api3"], "", "⭘○○◌"),
        ([], "◀ web  api  claude ▶", "●⭘◌"),
    ],
)
def test_a_footer_whose_tab_is_unknown(
    shared, watching, isolated_home, tabs, names, dots
):
    rows = [entry("claude", "working"), *map(entry, tabs), entry("web", "done")]
    for i, item in enumerate(rows):
        item["session"] = f"codex_tab-{i}-1" if item["name"] in tabs else str(i)
    path = roster.roster_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows))
    (isolated_home / "api" / ".git").mkdir(parents=True)
    a, b = shared
    a["workspace"]["cwd"] = str(isolated_home / "api")
    shared_read(b)
    navigation: list[tuple[str, str]] = []
    band.render({"thread": a}, 120, [], navigation)
    assert bool(navigation) is bool(names)
    top, bottom = shared_read(a)["children"]
    assert flatten(top).endswith(names)
    assert ("▶" in flatten(top)) is bool(names)
    assert flatten(bottom).endswith(dots)


@pytest.mark.parametrize(
    ("shown", "names", "dots"),
    [
        # Left with a `/new`.
        (5, "◀ claude  review  web ▶", "○●○"),
        # Local, or without the footer.
        (None, "◀ web  api  claude ▶", "●○○○"),
        # Displayed by another tab.
        (1, "◀ web  api  claude ▶", "●○○○"),
    ],
)
def test_a_footer_takes_the_place_of_the_conversation_its_tab_left(
    shared, watching, isolated_home, monkeypatch, shown, names, dots
):
    (isolated_home / "api" / ".git").mkdir(parents=True)
    now, own = shared
    for thread in shared:
        thread["workspace"]["cwd"] = str(isolated_home / "api")
    if shown:
        with monkeypatch.context() as patch:
            at = time.time() - shown
            patch.setattr(time, "time", lambda: at)
            shared_read(own)
    listed = entry("review" if shown == 5 else "api") | {
        "session": "codex_" + own["id"]
    }
    path = roster.roster_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([entry("claude"), listed, entry("web")]))
    top, bottom = shared_read(now)["children"]
    assert flatten(top).endswith(names)
    assert flatten(bottom).endswith(dots)


@pytest.mark.parametrize("left", [True, False])
def test_a_footer_shows_the_state_of_a_conversation_not_listed_yet(
    shared, watching, isolated_home, left
):
    now, _ = shared
    rows = [entry("claude")]
    if left:
        rows.append(entry("alpha", "done") | {"session": "codex_tab-1-1"})
    path = roster.roster_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows))
    shared_codex.activity(
        codex.home(), "codex_" + now["id"], "turn", "working", True, "123:server"
    )
    own = {"type": "text", "props": {"color": "red"}, "children": ["●"]}
    assert json.dumps(own) in json.dumps(shared_read(now))


def test_a_footer_without_a_watcher_starts_one(shared, monkeypatch):
    started = []
    monkeypatch.setattr(band, "_started_at", float("-inf"))
    monkeypatch.setattr(band.watcher, "is_watching", lambda: False)
    monkeypatch.setattr(band.watcher, "watch_codex", lambda: started.append(1))
    path = roster.roster_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([entry("left"), entry("behind")]))
    for thread in (*shared, *shared):
        body = flatten(shared_read(thread))
    assert started == [1]
    assert "alpha" in body
    assert "behind" not in body


@pytest.mark.parametrize(
    "damage", ["missing", "duplicate", "name", "state", "since", "queued", "id"]
)
def test_invalid_local_roster_keeps_shared_pair(sample, shared, damage):
    _, entries, path = sample
    if damage == "missing":
        entries.append({})
    elif damage == "duplicate":
        entries.append(entries[0])
    else:
        entries[0]["session" if damage == "id" else damage] = None
    path.write_text(json.dumps(entries))
    a, b = shared
    assert shared_read(a)["type"] == "row"
    assert flatten(shared_read(b)).endswith("○●")


def test_shared_single_neighbour_budget(shared, monkeypatch):
    a, b = shared
    a["workspace"]["cwd"] = "/src/" + "a" * 32
    monkeypatch.setattr(band, "columns", lambda: 60)
    shared_read(b)
    top = shared_read(a)["children"][0]
    assert "beta" in flatten(top)
    assert band.width(flatten(top)) <= 54


def test_shared_failed_write(shared, monkeypatch):
    a, b = shared
    clock = [100.0]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    shared_read(a)

    def failed(*args):
        raise OSError

    with monkeypatch.context() as patch:
        patch.setattr(band.shared_codex.state, "update", failed)
        body = flatten(shared_read(b))
        assert "[Codex]" not in body
        assert "alpha" in body
        assert "beta" in body
        assert body.endswith("○●")
    shared_read(b)
    monkeypatch.setattr(band.shared_codex.state, "update", failed)
    assert shared_read(a)["type"] == "col"
    clock[0] += 11
    assert shared_read(a)["type"] == "row"


@pytest.mark.parametrize("delay", [11, 86401, 30 * 86400])
def test_shared_stalled_approval(shared, monkeypatch, delay):
    a, b = shared
    clock = [100.0]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    home = codex.home()
    key = "codex_" + a["id"]
    shared_read(a)
    for turn in ("one", "two"):
        band.shared_codex.activity(
            home, key, turn, "working", True, band.procs.codex_server()
        )
    band.shared_codex.activity(
        home, key, "two", "waiting", False, band.procs.codex_server()
    )
    clock[0] += delay
    assert shared_read(b)["type"] == "row"
    shared_read(a)
    band.shared_codex.activity(
        home, key, "one", "done", False, band.procs.codex_server()
    )
    band.shared_codex.activity(
        home, key, "one", "working", True, band.procs.codex_server()
    )
    assert {
        row["session"]: row["state"] for row in band.shared_codex.presence(home, None)
    }[key] == "waiting"


def test_shared_replayed_prompt(shared):
    a, _ = shared
    shared_read(a)
    home = codex.home()
    key = "codex_" + a["id"]
    for i in range(10):
        band.shared_codex.activity(
            home, key, str(i), "working", True, band.procs.codex_server()
        )
    band.shared_codex.activity(
        home, key, "9", "waiting", False, band.procs.codex_server()
    )
    band.shared_codex.activity(
        home, key, "9", "working", True, band.procs.codex_server()
    )
    assert band.shared_codex.presence(home, None)[0]["state"] == "waiting"
    band.shared_codex.activity(
        home, key, "0", "working", True, band.procs.codex_server()
    )
    assert band.shared_codex.presence(home, None)[0]["state"] == "waiting"


@pytest.mark.parametrize(("pid", "start"), [(456, "new"), (123, "reused")])
@pytest.mark.parametrize("gap", [1, 86401])
def test_shared_server_restart(shared, monkeypatch, pid, start, gap):
    a, b = shared
    clock = [100.0]
    monkeypatch.setattr(time, "time", lambda: clock[0])

    def send(event, turn):
        codex.record({"session_id": a["id"], "hook_event_name": event, "turn_id": turn})

    send("UserPromptSubmit", "first")
    send("PermissionRequest", "first")
    shared_read(a)
    shared_read(b)

    def states():
        return {
            r["session"]: r["state"]
            for r in band.shared_codex.presence(codex.home(), None)
        }

    key = "codex_" + a["id"]
    assert states()[key] == "waiting"
    clock[0] += gap
    monkeypatch.setattr(
        band.procs,
        "_codex_parent",
        lambda: (pid, start, ["app-server", "--listen", "unix://"]),
    )
    shared_read(a)
    shared_read(b)
    assert states()[key] == ""
    send("UserPromptSubmit", "next")
    assert states()[key] == "working"


@pytest.mark.parametrize("event", ["Stop", "footer"])
@pytest.mark.parametrize(("pid", "start"), [(456, "new"), (123, "reused")])
def test_shared_delayed_writer(shared, monkeypatch, event, pid, start):
    a, b = shared

    def send(event, turn):
        codex.record({"session_id": a["id"], "hook_event_name": event, "turn_id": turn})

    shared_read({"id": str(uuid4()), "workspace": {"cwd": "/old"}})
    send("UserPromptSubmit", "first")
    shared_read(a)
    method = "open_append" if event == "Stop" else "update"
    update = getattr(band.shared_codex.state, method)

    def after_restart(*args):
        # The old request already captured its parent before waiting on the lock.
        monkeypatch.setattr(band.shared_codex.state, method, update)
        monkeypatch.setattr(
            band.procs,
            "_codex_parent",
            lambda: (pid, start, ["app-server", "--listen", "unix://"]),
        )
        send("UserPromptSubmit", "next")
        send("PermissionRequest", "next")
        shared_read(a)
        assert shared_read(b)["type"] == "col"
        return update(*args)

    monkeypatch.setattr(band.shared_codex.state, method, after_restart)
    if event == "Stop":
        send(event, "first")
    else:
        shared_read(a)
    assert shared_read(a)["type"] == "col"
    states = {
        row["session"]: row["state"]
        for row in band.shared_codex.presence(codex.home(), None)
    }
    assert states == {"codex_" + a["id"]: "waiting", "codex_" + b["id"]: ""}


@pytest.mark.parametrize("event", ["Stop", "footer"])
def test_shared_delayed_replace(shared, monkeypatch, event):
    a, b = shared

    def send(event, turn):
        codex.record({"session_id": a["id"], "hook_event_name": event, "turn_id": turn})

    shared_read({"id": str(uuid4()), "workspace": {"cwd": "/old"}})
    send("UserPromptSubmit", "first")
    shared_read(a)
    state = band.shared_codex.state
    target = band.shared_codex.os if event == "Stop" else state
    method = "write" if event == "Stop" else "_replace"
    old_replace = getattr(target, method)
    monkeypatch.setattr(state, "LOCK_SECONDS", 0)

    def after_restart(path, text, **kwargs):
        # The old writer has passed every check. The new server has outwaited
        # the file lock and proceeds while the old replacement is pending.
        monkeypatch.setattr(target, method, old_replace)
        monkeypatch.setattr(
            band.procs,
            "_codex_parent",
            lambda: (456, "new", ["app-server", "--listen", "unix://"]),
        )
        send("UserPromptSubmit", "next")
        send("PermissionRequest", "next")
        shared_read(a)
        assert shared_read(b)["type"] == "col"
        return old_replace(path, text, **kwargs)

    monkeypatch.setattr(target, method, after_restart)
    if event == "Stop":
        send(event, "first")
    else:
        shared_read(a)
    assert shared_read(a)["type"] == "col"
    states = {
        row["session"]: row["state"]
        for row in band.shared_codex.presence(codex.home(), None)
    }
    assert states == {"codex_" + a["id"]: "waiting", "codex_" + b["id"]: ""}


def test_shared_same_file_contention(shared, monkeypatch):
    a, b = shared
    shared_read(a)
    shared_read(b)
    module = band.shared_codex
    monkeypatch.setattr(module.state, "LOCK_SECONDS", 0)
    path = module.index(codex.home(), band.procs.codex_server())
    with locks.exclusive(path / module.state.LOCK_NAME, 0):
        assert shared_read(a)["type"] == "col"
        assert shared_read(b)["type"] == "col"


def test_shared_reparented_during_identification(monkeypatch):
    parents = iter([123, 1])
    monkeypatch.setattr(band.procs.os, "getppid", lambda: next(parents, 1))
    monkeypatch.setattr(
        band.procs, "info", lambda pid: band.procs.ProcInfo(1, "codex", "replacement")
    )
    monkeypatch.setattr(
        band.procs, "_codex_args", lambda pid: ["app-server", "--listen", "unix://"]
    )
    assert band.procs.codex_server() is None


def test_shared_activity_contention(shared, monkeypatch):
    a, b = shared
    module = band.shared_codex
    monkeypatch.setattr(module.state, "LOCK_SECONDS", 0)
    key = "codex_" + a["id"]
    server = band.procs.codex_server()

    def send(event):
        codex.record(
            {"session_id": a["id"], "turn_id": "turn", "hook_event_name": event}
        )

    send("UserPromptSubmit")
    shared_read(a)
    shared_read(b)
    path = module._turn_path(module.index(codex.home(), server), key)

    def status():
        return {r["session"]: r["state"] for r in module.presence(codex.home(), None)}[
            key
        ]

    with locks.exclusive(path.with_suffix(".lock"), 0):
        send("PermissionRequest")
    assert status() == "waiting"
    send("Stop")
    assert status() == "done"


@pytest.mark.parametrize(
    ("later", "expected"), [("Stop", "done"), ("UserPromptSubmit", "waiting")]
)
def test_shared_event_order(shared, monkeypatch, later, expected):
    a, b = shared
    module = band.shared_codex
    monkeypatch.setattr(module.state, "LOCK_SECONDS", 0)
    key = "codex_" + a["id"]

    relative = iter(
        [100, 150, 300, 200, 400, 500]
        if later == "UserPromptSubmit"
        else [100, 150, 200, 400, 300, 500]
    )
    system = iter(range(1000, 7000, 1000))
    monkeypatch.setattr(time, "monotonic_ns", lambda: next(relative))
    monkeypatch.setattr(time, "clock_gettime_ns", lambda clock: next(system))
    for name in ("UserPromptSubmit", "Stop"):
        codex.record(
            {"session_id": a["id"], "turn_id": "previous", "hook_event_name": name}
        )

    def send(event):
        codex.record(
            {"session_id": a["id"], "turn_id": "turn", "hook_event_name": event}
        )

    send("UserPromptSubmit")
    shared_read(a)
    shared_read(b)

    def status():
        return {r["session"]: r["state"] for r in module.presence(codex.home(), None)}[
            key
        ]

    original = module.state.open_append

    def delayed(path):
        monkeypatch.setattr(module.state, "open_append", original)
        send(later)
        assert status() == ("done" if later == "Stop" else "working")
        return original(path)

    monkeypatch.setattr(module.state, "open_append", delayed)
    send("PermissionRequest")
    assert status() == expected
    send("UserPromptSubmit")
    assert status() == expected


def test_shared_journal_incremental(shared, monkeypatch):
    a, _ = shared
    module = band.shared_codex
    home = codex.home()
    key = "codex_" + a["id"]
    server = band.procs.codex_server()
    calls = []
    original = module._apply

    def track(item, event):
        calls.append(event["turn"])
        original(item, event)

    monkeypatch.setattr(module, "_apply", track)
    for i in range(100):
        module.activity(home, key, str(i), "working", True, server)
    shared_read(a)
    shared_read(a)
    assert len(calls) == 100
    module.activity(home, key, "99", "waiting", False, server)
    shared_read(a)
    assert len(calls) == 101


def test_shared_stalled_presence(shared, monkeypatch):
    a, b = shared
    module = band.shared_codex
    monkeypatch.setattr(module.state, "LOCK_SECONDS", 0)
    clock = [100.0]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    shared_read(a)
    shared_read(b)
    path = module.index(codex.home(), band.procs.codex_server())
    with locks.exclusive(path / module.state.LOCK_NAME, 0):
        for _ in range(12):
            clock[0] += 1
            assert shared_read(a)["type"] == "col"
            assert shared_read(b)["type"] == "col"


def test_shared_short_append(shared, monkeypatch):
    a, b = shared
    module = band.shared_codex
    key = "codex_" + a["id"]

    def send(event, turn):
        codex.record({"session_id": a["id"], "turn_id": turn, "hook_event_name": event})

    def status():
        return {r["session"]: r["state"] for r in module.presence(codex.home(), None)}[
            key
        ]

    send("UserPromptSubmit", "first")
    shared_read(a)
    shared_read(b)
    write = module.os.write
    with monkeypatch.context() as patch:
        patch.setattr(module.os, "write", lambda fd, data: write(fd, data[:12]))
        send("PermissionRequest", "first")
    assert status() == "working"
    send("Stop", "first")
    assert status() == "done"
    send("UserPromptSubmit", "second")
    send("PermissionRequest", "second")
    module._cursor.cache_clear()
    assert status() == "waiting"


def test_shared_cross_process_clock(shared, monkeypatch):
    a, b = shared
    module = band.shared_codex
    key = "codex_" + a["id"]
    shared_read(a)
    shared_read(b)
    for name, relative, system, expected in [
        ("UserPromptSubmit", 100, 1000, "working"),
        ("PermissionRequest", 300, 2000, "waiting"),
        ("Stop", 200, 3000, "done"),
    ]:
        with monkeypatch.context() as patch:
            patch.setattr(time, "monotonic_ns", lambda value=relative: value)
            patch.setattr(time, "clock_gettime_ns", lambda clock, value=system: value)
            codex.record(
                {"session_id": a["id"], "turn_id": "turn", "hook_event_name": name}
            )
        assert {r["session"]: r["state"] for r in module.presence(codex.home(), None)}[
            key
        ] == expected


@pytest.mark.parametrize(
    ("earlier", "later", "expected"),
    [
        ("PermissionRequest", "Stop", "done"),
        ("UserPromptSubmit", "PermissionRequest", "waiting"),
    ],
)
@pytest.mark.parametrize("tie", [False, True])
def test_shared_stall_identifying_parent(
    shared, monkeypatch, earlier, later, expected, tie
):
    a, b = shared
    key = "codex_" + a["id"]

    def send(event, turn):
        codex.record({"session_id": a["id"], "turn_id": turn, "hook_event_name": event})

    send("UserPromptSubmit", "old")
    send("Stop", "old")
    if earlier != "UserPromptSubmit":
        send("UserPromptSubmit", "current")
    shared_read(a)
    shared_read(b)
    parent = band.procs.codex_server

    def delay():
        monkeypatch.setattr(band.procs, "codex_server", parent)
        send(later, "current")
        shared_read(b)
        return parent()

    monkeypatch.setattr(band.procs, "codex_server", delay)
    if tie:
        stamp = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
        monkeypatch.setattr(time, "clock_gettime_ns", lambda clock: stamp)
    send(earlier, "current")
    for _ in range(2):
        assert {
            r["session"]: r["state"]
            for r in band.shared_codex.presence(codex.home(), None)
        }[key] == expected
        band.shared_codex._cursor.cache_clear()


def test_the_footer_gets_what_the_watcher_it_starts_needs():
    config = json.loads((PLUGIN / ".codex-plugin/mcp.json").read_text())
    server = config["mcpServers"]["cc-tty"]
    assert set(server["env_vars"]) == {
        "CC_TTY_CONFIG_DIRS",
        "CODEX_HOME",
        "DBUS_SESSION_BUS_ADDRESS",
        "XDG_RUNTIME_DIR",
        "XDG_STATE_HOME",
    }


def test_shared_order_with_multiple_displays(shared, monkeypatch):
    a, b = shared
    c = {
        "id": "00000000-0000-4000-8000-000000000003",
        "workspace": {"cwd": "/aardvark"},
    }
    module = band.shared_codex
    server = band.procs.codex_server()

    def read(thread, pid, second):
        with monkeypatch.context() as patch:
            patch.setattr(module.os, "getpid", lambda: pid)
            patch.setattr(time, "time", lambda: second)
            return [
                r["name"]
                for r in module.presence(
                    codex.home(), thread, server if thread else None
                )
            ]

    alpha, beta, aardvark = "alpha", "beta", "aardvark"
    assert read(a, 1, 100) == [alpha]
    assert read(b, 2, 101) == [alpha, beta]
    assert read(a, 3, 102) == [alpha, beta]
    order = [alpha, beta, aardvark]
    assert read(c, 4, 103) == order
    assert read(a, 1, 104) == order
    assert read(c, 4, 105) == order
    assert read(a, 3, 106) == order
    assert read(None, 5, 107) == order
    assert read(b, 2, 108) == order
    # The first display stalls. Alpha remains visible from the other one.
    assert read(c, 4, 114) == order
    assert read(None, 5, 114) == order
    assert read(a, 1, 115) == order
    # When all displays expire, returning in reverse order is stable too.
    assert read(c, 4, 126) == [aardvark]
    assert read(b, 2, 127) == [beta, aardvark]
    assert read(a, 3, 128) == order
