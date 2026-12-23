# CLAUDE.md

Guidance for Claude Code (and humans) working in this repository.

## What this is

`cc-tty` integrates Claude Code with the terminal its sessions run in, through one
backend per terminal and platform: Ghostty is the reference terminal (Linux, macOS),
the backend interface (`terminals/`) open to others, Windows included. It ships as a
Claude Code plugin named `cc-tty` (hooks, a mod, five skills that are also slash
commands: `/cc-tty:…`, tools `mcp__cc-tty__…`) and as a Python CLI (PyPI `cc-tty`).
Features:

- the band: every session in the terminal listed under each prompt, a dot per session in
  its state's color, walked with keys (the session before or after, the questions
  waiting, the sessions at work);
- the bell: a session that waits for its user rings its tab;
- the automatic switches (`auto_switch`): once the user is idle, the watcher brings
  the sessions waiting for them to the front in turn;
- hand work on another repository over to a Claude tab (an open one on that repository,
  or a new one, named `<sender> > <repository>` with `parent_in_name` on) or a Codex one, after
  asking the user; each new session named after its repository;
- tabs, windows and panes from one request (`open-tab`, `open-tabs`, `split`), and
  `run_in_terminal`: a command that keeps running or needs the user offered a pane or
  a tab;
- remember Claude and Codex sessions and the tabs cc-tty opens, and reopen the ones a crash
  or a kill interrupted, in their windows and tab order, each on its own account.

`README.md` is the user-facing pitch (also the PyPI page: absolute links only), the site
(branch `gh-pages`) its web page; details live in `docs/` (`band.md`, `cli.md`,
`configuration.md`, `troubleshooting.md`, `how-it-works.md`, `development.md`), the
security policy in `SECURITY.md`. All but `development.md` are also pages of the site.

## Layout

- `.claude-plugin/marketplace.json` — a single-plugin marketplace: `plugin/` from
  `main`, a `git-subdir` source over HTTPS (a `github` source clones over SSH).
- `plugin/` — the plugin, the one folder that ships (Claude Code copies only it into
  its cache, the plugin directory takes only it); every path a hook, the mod or a
  skill uses stays inside. Its entries, named from it:
  - `.claude-plugin/plugin.json` (manifest, options, the directory listing's fields)
    and `icon.png`, which it names;
  - `README.md` — the plugin's own: what it is, and the full list of what it runs,
    reads and stores, which the directory's review reads (the root `README.md`
    links to it).
- `hooks/hooks.json` — `SessionStart` / `Stop` / `SessionEnd` call
  `scripts/cc-tty hook …` (the first two also snapshot the layout, detached, when the
  watcher does not run), and
  `modules` loads the mod `hooks/register.ts`.
- `hooks/register.ts` — the mod (Claude Code function hooks, TypeScript), whose
  entry reads the options into an `Options` value, creates the `Session` value the
  hooks keep their state in (passed next to `$`; no module-level state) and
  registers the hooks, the work done by the modules below. It names each
  new session after its repository (`/rename` through `$.command.run`, from a
  `$.clock.after` timer since the start hook may not run commands), once
  `session.start` (interactive) is heard, unless `classic.SessionStart` told it
  resumed or forked a conversation (an organization's plugin may keep that event
  from this one: `auto-name` then reads the `source` the `SessionStart` command hook
  recorded), or it runs in a tab cc-tty opened (`CC_TTY_RUN_ID`),
  or `auto_name` is off; the `hand_over`
  tool, plus a `tool.call` guard asking before
  Edit/Write/NotebookEdit/Bash touch another repository or `run_in_terminal` runs in
  one ("Keep working here" is kept
  per repository in `$.state`, whose contract is `types/cc-tty.d.ts`, until an hour
  without touching it, or for every repository for the whole session; nothing is asked
  when the conversation, read by the session's model, already says to work here), both left out as the `hand_over` option says (`here`, or
  `terminal` outside a supported terminal), and the `report_back` tool a session that got a task calls to
  keep the one that handed it over posted (progress, decision needed, done), delivering
  only to a session remembered as having handed it one (a task the plugin's own send
  delivered, `session.receive`, for a day; `CC_TTY_HANDED_OVER_BY`); the `run_in_terminal` tool and a `Bash` guard offering a pane or tab for commands that
  keep running or need a human, the tool's command meeting first what Bash's would:
  Claude Code's verdict on it (`$.tool.check`, at the tool's `tool.check`), then the
  hooks set on Bash, through a `Bash` call of the mod's own that runs nothing
  (`$.tool.call`, at `tool.run`); it records (`signal`) the session's `session.state`
  (working, waiting, done; a finished turn whose answer, read once idle
  `classify_answers_delay` seconds, leaves something to the user is waiting), which rings the tab and feeds the queue of sessions waiting, and
  draws the band of the sessions (`AbovePrompt`, or `SessionMode` with `band` `hint`) from `waiting/sessions.json`, `trail.json` and `pending.json`. What Claude must know to use the tools lives in their
  descriptions: an organization's plugin may keep a person's plugins out of the system
  prompt (`prompt.compose`). It delegates all machine work to `scripts/cc-tty`
  (`route`, `open-tab`, `split`, `focus`, `signal`) through `$.process.run`.
- The mod's modules, imported from `register.ts` (`hooks.json` names the entry
  only). Pure ones, importing only types and each other: `shell.ts` (the Bash
  lexer), `paths.ts`, `wrappers.ts` (the command a simple command runs, past
  `env`, `sudo`, `timeout`, `uv run`…: one table for the two analyses that follow),
  `bash-targets.ts` (the places a `Bash` command line writes, and those a command its
  tables do not know may change, the `cd`s followed, for the cross-repository guard), `watched.ts` (whether a
  command line starts something that keeps running, is watched or needs a human,
  with `run_commands_also`/`run_commands_never`, and the `--name` a `claude` it
  starts takes), `options.ts`, `keys.ts` (the
  walking keys and their names), `band-model.ts` (what the band shows, one model
  for both bands). The others take `$`: `cli.ts` (`cc-tty` runs, routes,
  paths), `session.ts`, `signal.ts`, `answers.ts` (a finished turn's answer
  read by a small model, `classify_answers`), `context.ts` (whether the conversation
  already says where the work on another repository goes, and whether a command the
  tables do not know changes it, in one `$.model.fork`), `ask.ts`, `kept-here.ts`, `hand-over.ts`
  (`hand_over`, `report_back`, the cross-repository guard), `run.ts`
  (`run_in_terminal` and the `Bash` guard), `naming.ts`, `watcher.ts` (the
  watcher's files followed, the walks), `band.ts` (the band drawn above the prompt
  or in the hint line).
- `skills/` — the skills Claude picks from plain requests (`restore`, `tab`
  (and windows), `split`, `sessions`, `doctor`), also slash commands. Each tells how to run
  `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/cc-tty …`, unquoted so their `allowed-tools`
  rules match: `Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/cc-tty ps:*)` for a command
  with any arguments, the same without `:*` for one exact command line (`… list
  --all`). Only command lines that open, close or start nothing in Ghostty are
  pre-approved, each named in `tests/test_skills.py`, which also parses every command
  line the skills show. When a CLI
  option changes, update the skills that mention it. Descriptions stay under 250
  characters, without `<` or `>` (`tests/test_skills.py`): Claude Code lists every
  plugin's skills within one budget, dropping descriptions once it is spent.
- `scripts/cc-tty` — entry point used by the plugin; puts `src/` on `sys.path`, so the
  plugin runs without installing the package.
- `src/cc_tty/`
  - `state.py` — the state directory (`~/.local/state/cc-tty/`) and its files:
    atomic writes (a unique temporary name, then a replace), read-modify-writes
    under the directory's lock (`update`), unreadable content noted in
    `rejected.log`. Write state files through it.
  - `registry.py` — the plugin's own session records (`sessions/`).
  - `agents.py` — session keys and launch and resume arguments for each agent
  - `names.py` — the one list of tab names of both agents: those taken, the lock
    held while one is given, and the names given to processes (`names.json`).
  - `naming.py` — name a fresh Codex thread before its interactive resume, start
    Codex's shared daemon
  - `codex_tabs.py` — every Codex tab, found from its process, hooks or not: its
    conversation (told by its command line or the daemon, never guessed), its
    name and the session record each look keeps of it.
  - `codex_title.py` — what Codex writes in a tab's title, by its configuration.
  - `codex_config.py` — the status line and title items of Codex's configuration.
  - `codex_daemon.py` — requests to Codex's shared app server (JSON-RPC in a
    WebSocket over its Unix socket).
  - `codex_turns.py` — the turns of the daemon's conversations shown in tabs: whether one
    is at work, which tabs can take a task, and starting a turn with one (`start-turn`).
  - `codex.py` — Codex hook events and the index of live conversations
  - `codex_guard.py` — the Codex `PreToolUse` guard: a command or a patch changing
    another repository refused, its reason having Codex ask the user, unless the
    command, which the tables do not know, changes nothing there, or the conversation, read by an ephemeral `codex exec`, or an answer kept per conversation
    (`codex-guard.json`) settles where that work goes.
  - `bindings.py` — live Codex client identity and fresh focus checks.
  - `marker.py` — encode and read the launch ID in Codex status line items.
  - `codex_keys.py` — optional shared Codex keyboard navigation and terminal relay.
  - `codex_setup.py` — one-time status line selection on the installed plugin’s first trusted session start.
  - `shared_codex.py` — the journals of the daemon's hooks (each conversation's turn
    state) and the presence its footers record, which a footer shows while no watcher
    runs.
  - `claude.py` — read-only access to Claude Code's files (config dirs, accounts, live
    sessions, transcripts).
  - `restore.py` — interrupted-session detection, the dating of the ends nothing
    recorded (`settle`), batching, account, repository and name filters, resume
    command.
  - `attention.py` — whether a session works or waits for its user (`ps`, `next`),
    recorded by the mod (`signal`) or, for a Codex tab, read from Codex's hooks, the
    options of the last mod to speak, which the Codex tabs follow, and the bell rung on
    its terminal (by the watcher for a Codex tab).
  - `waiting/` — the sessions waiting for the user and the automatic switches to
    them; imports go one way, `files` → `lock`, `roster` → `moves` → `watcher`, and
    `__init__.py` holds only the docstring:
    - `files.py` — the state files the watcher, the CLI and the mods share
      (`pending.json`, `trail.json`, `answering.json`, pause, cancel, reload,
      keystroke, event log, the running watcher's record `watcher.json` and the
      request that it step down), with their readers and writers;
    - `roster.py` — every session in Ghostty, listed for the mod's band in the
      `order` option's order (Ghostty's tabs, the panes of a tab learned as the
      user moves between them; waiting first; by start), and the queue of those
      waiting for the user;
    - `lock.py` — the running watcher's lock (`is_watching`), which the hooks ask
      after without importing the watcher;
    - `moves.py` — the moves made from a band (`waiting back`, `forward`, `to`);
    - `publications.py` — watches state directories through inotify or kqueue so a
      concurrent publication invalidates a shared focus check.
    - `watcher.py` — the watcher (`watch`, one per machine, running while sessions
      are open in Ghostty) that, with `auto_switch` on, brings them to the front in
      turn once the user is idle, announcing each switch. Each tick reads
      (`observe`), writes what it saw (`publish`), then applies `decide`, which
      touches no file. `ensure_watching` has a watcher of an earlier version step
      down for the one it starts, which waits for the lock.
  - `idle.py` — seconds since the last keyboard or mouse input (Mutter, IOKit), and
    the spells of idleness the watcher follows (`Activity`: a key ends one, mouse
    input only when seen again within a second).
  - `dbus.py` — D-Bus calls over one kept connection per bus, standard library only
    (string arguments, any reply): the idle time and the accessibility tree the
    watcher asks every second, without a `gdbus` or PyGObject.
  - `runs.py` — records of every tab cc-tty opens (Claude or `--run` command),
    run through `commands/exec_run.py`, the launcher that follows the tab's process
    and Claude session and records how it ended.
  - `selfcmd.py` — argv to run cc-tty itself in another process (`python -I`).
  - `redact.py` — home paths, emails and `login@host` titles masked out of what
    `doctor` and `waiting log` print.
  - `locks.py` — exclusive file locks given up at a deadline (the split and tab
    locks).
  - `layout.py` — snapshots of windows and tab order (taken by the watcher as it reads
    the tabs, else in the background by the `SessionStart` and `Stop` hooks), and the
    grouping `restore` follows.
  - `terminals/` — the `Backend` interface and `terminals.backend()`, which picks one
    per terminal and platform at run time; Ghostty's, the reference, in
    `terminals/ghostty/`: `linux.py`
    (`+new-tab`, D-Bus, the new-window bootstrap script, splits through an included
    config), `macos.py` (AppleScript via `osascript`, values passed as `on run argv`
    arguments), `a11y.py` (windows and tabs from the accessibility tree, over the
    accessibility bus through `dbus.py`, asking only Ghostty).
  - `sessions.py` — running sessions across config dirs (name, account, repo, tab),
    lookup by name or id.
  - `delegate.py` — sessions of a repository (`route`), a new session's name, the
    new-tab command.
  - `accounts.py` — the account a new terminal would start `claude` on in a
    directory (`direnv exec`, and the user's `$SHELL -i` when direnv sets nothing),
    which new tabs pin.
  - `repos.py` — repository root of a path, linked worktrees mapped to their main repo,
    those of a bare repository to its directory.
  - `procs.py` — process helpers, `/proc` on Linux and `ps` (C locale, UTC) on macOS:
    whether a process draws in Ghostty (`in_supported_terminal`: `TERM_PROGRAM` first), pid
    liveness with start time, environment variables, a tab's processes, Claude's pid,
    the boot time (`sysctl` on macOS).
  - `shell.py`, `wrappers.py`, `bash_targets.py` — the twins of the mod's `shell.ts`,
    `wrappers.ts` and `bash-targets.ts`: the places a shell command line writes or may
    change, for the Codex guard (`codex_guard.py`), which runs no TypeScript.
  - `cli.py` — argparse: every command and its options, each pointing at its handler.
  - `commands/` — one module per command, exposing `run(args) -> int`, and the
    helpers several share: `_pick.py` (one session or command tab by name or id),
    `_selection.py` (the interrupted sessions a `list` or `restore` picks, and where
    each stopped).
- `types/cc-tty.d.ts` — the contract of the mod's `$.state` values. (The last entry of
  `plugin/`.)
- `.github/` — the workflows (`ci.yml`, `integration.yml`) and their scripts:
  `gate.py` (the one check `main` requires), `commit_range.py` (the commits
  commitizen checks), `site_docs.py` (the documents rendered into the site's pages),
  `macos-allow-ghostty-automation.sh` (the Automation grant on the macOS runners).
- `tests/` — the unit tests, `tests/mod/` the mod's (`world.ts`, the engine they
  run against), `tests/fixtures/` what both sides read, `tests/integration/` the
  tests against a real Ghostty. `tests/mod/run` runs the mod's tests from a copy of
  `plugin/` with `tests/mod` and `tests/fixtures` in its `tests/`, as `claude plugin
  test` finds tests only under the plugin's folder: their imports (`../../hooks/…`)
  resolve in that copy.

## Commands

```sh
uv sync                              # dev env (all groups)
uv run pytest                        # tests
uv run pre-commit run --all-files    # ruff check, ruff format, mypy, vermin
claude plugin validate --strict --profile directory plugin   # the plugin, as the engine and the directory read it
claude plugin validate --strict .    # the marketplace
tests/mod/run                        # type-checks and runs the mod's tests against the engine
```

The mod's API types are written by Claude Code into `plugin/.claude-plugin/types/`
(ignored) when it loads the plugin from a watched folder; `claude plugin validate`
type-checks the mod (and, in `tests/mod/run`, its tests) against them (there is no `tsconfig.json`). It
reports a type error as a warning, and any warning is a failure: the CI runs it with
`--strict`.
Dev install: symlink the repo's `plugin/` to `<claude config dir>/skills/cc-tty`; Claude Code
loads it as `cc-tty@skills-dir` (the name comes from `plugin.json`, not from the link's name) and reloads it on save.
`cc-tty waiting reload` has every session with the band run `/reload-plugins`, a
plugin loaded from a checkout only (not from `plugins/cache/`);
the watcher restarts itself on new code.

Commit messages follow Conventional Commits (checked by commitizen in `commit-msg` and
in CI): python-semantic-release derives versions and the changelog from them.

## Issues and pull requests

The work is driven by pacenotes (the `pacenotes` plugin, skills `/pacenotes:…`): an
issue's description is the spec of its work, its labels say what it is and where it
stands, and it goes through the skills `new`, `refine`, `implement`, `review`,
`verify` and `merge` (`deliver` and `autopilot` chain them). Its pull requests go to
`develop`, the default branch; `main` takes only the release pull request (below).

Decisions taken on this repository's issues are in `.pacenotes/decisions/`, one file each: read those about what you change, and ask before going against one. <!-- pacenotes:decisions -->

## Branches and releases

- Work on `develop` (the default branch). Never commit or push to `main`: a ruleset
  allows only the owner's pull requests from `develop` (merge commit only, check
  `gate`, which fails unless `main-guard`, `lint`, `commitizen`, `mod`, `build` and
  the tests succeeded); its one bypass is the release deploy key.
- Releasing = the owner merging a pull request `develop` → `main`. The CI `release` job
  bumps the version (`pyproject.toml`, `__init__.py`, `plugin/.claude-plugin/plugin.json`),
  updates `CHANGELOG.md` and `uv.lock`, commits and tags `vX.Y.Z` (`semantic-release
  version --no-push`), then pushes both in one `git push --atomic` over SSH with the
  `RELEASE_DEPLOY_KEY` secret (environment `pypi`, limited to `main`); the run its
  release commit triggers skips the job. `package` builds from the tag with no right
  but to read; `publish` (environment `pypi`, which PyPI's trusted publisher names
  with `ci.yml`) uploads those files to PyPI and makes the GitHub release, each step
  safe to run twice: re-run it, or dispatch `ci` on `main` with `tag`. `merge-back` merges `main` into `develop` with `GITHUB_TOKEN`.
  `site`, after `publish`, renders the tag's documents into the site's pages and
  pushes them to `gh-pages` with `GITHUB_TOKEN`, for the latest release only;
  nothing waits for it, and it runs again like `publish`.
  python-semantic-release is locked in `uv.lock` (group `release`), every action
  pinned to a commit. Never edit versions or `CHANGELOG.md` by hand.
- `gh-pages` is an orphan branch holding the static site
  (https://toilal.github.io/cc-tty/, GitHub Pages from the branch, no build) and the
  demo video the README shows; edit it in a worktree (`.claude/worktrees/gh-pages`).
  Its `docs/` (a page per document: `docs/band.md`, `cli.md`, `configuration.md`,
  `troubleshooting.md`, `how-it-works.md` and `CHANGELOG.md`) is written by
  `.github/scripts/site_docs.py` (markdown-it-py, group `site` of `uv.lock`) from
  the markdown of the latest release: never edit it by hand. The pages' look is the
  branch's `docs.template.html` and `docs.css`; their paths are public (`llms.txt`,
  `sitemap.xml`). The script fails on a link between documents, an anchor or a
  repository file that does not resolve (`tests/test_site_docs.py` renders the
  checkout's documents).
- `demo` is an orphan branch holding the Brewly demo, the tooling that records and
  edits the README video (and its `demo-video` skill) and the plugin's icon script,
  kept out of the plugin's branches, which hold only the plugin and what builds,
  tests and documents it. Work on the demo or the video in its worktree
  (`.claude/worktrees/demo`, `git worktree add .claude/worktrees/demo demo`); it runs
  the plugin of the main checkout.
- Claude Code caches installed plugins by `plugin.json`'s `version`: unreleased changes
  never reach plugin users.

## Adding a command

Declare the command and its options in `cli.build_parser()` with `_add_command`, and
write `commands/<name>.py` with `run(args: argparse.Namespace) -> int`. A command the
plugin runs for itself takes `internal=True`, which leaves it out of `--help`'s list,
and is named in the Internal section of `docs/cli.md`; any other is documented there
with the user's. `cli.py` imports
nothing of the package but `__version__`: a command's module is imported only when it
runs (hooks run `hook` on every session start and end), so keep its imports to what
it needs and never import `cc_tty.commands` from library modules.

## Constraints

- **Standard library only** at runtime (`dependencies = []`): the plugin's hooks run
  `scripts/cc-tty` with the system `python3`, with no install step. Python ≥ 3.9, the
  `python3` macOS ships: every module starts with `from __future__ import annotations`
  (ruff adds it), and no 3.10+ API (`zip(strict=)`, `match`…); the CI runs the tests
  on 3.9.
- **A hook must never break a Claude session**: `commands/hook.py` swallows every error
  and exits 0. Keep it fast (the hooks have a 10 s timeout).
- **Tests never touch the real machine**: the autouse `isolated_home` fixture points
  `HOME`, `XDG_STATE_HOME` and `XDG_RUNTIME_DIR` at `tmp_path` and clears the
  Claude/Ghostty env vars. Never
  spawn Ghostty in tests; test `linux.bootstrap_script()` output instead. It also
  stubs `procs.environ_var` (the test process runs in a real tab) and
  `claude.executable`; never send real signals (patch `os.kill`). The autouse
  `no_stray_process` fixture fails a unit test that runs `ghostty`, `gdbus` or
  `osascript` (itself, or through a program it starts: stubs come first on `PATH`),
  starts a detached process, forks, signals a process it did not start, or
  starts any program (`ps` aside) without `@pytest.mark.spawns`.
- Integration tests (`tests/integration/`, opt-in with `CC_TTY_INTEGRATION=1`, see
  `docs/development.md`) drive a real Ghostty, latest release only. Locally, only under
  `XDG_RUNTIME_DIR="$(mktemp -d)" dbus-run-session` on Linux; never point them at the
  user's desktop Ghostty. Without the runtime directory of its own, the private bus's
  accessibility bus can take the desktop's socket path (see the accessibility bus
  below) and remove the file as it stops.
- mypy is strict on `plugin/src/`, for Linux and `--platform darwin`; vermin holds `plugin/src/`
  and `plugin/scripts/` to Python 3.9, older than mypy checks for. ruff (line length 88)
  formats and lints everything.
- **Linux and macOS are both supported**: terminal and platform code goes in
  `terminals/` (Ghostty's in `terminals/ghostty/`) or behind `procs.LINUX`; generic
  code names the terminal, not Ghostty (`terminal_id`, `in_supported_terminal`); tests
  must pass on both (CI runs macOS too) and never call `osascript`, `gdbus` or
  `ghostty` (patch `terminals.backend` or `subprocess.run`).
- The mod must never block work by failing: the guard's `.catch` lets the tool call
  through. What the user answered is another matter: a new tab they chose that fails
  to open, or an answer typed in their own words, refuses the call. `claude plugin validate` requires helpers that take `$` to be top-level
  function declarations (in an imported file too), `$` never stored, and a state
  value the state library reads or writes (`read`, `update`) named by an `atom` in
  the file that uses it: `register.ts` and `watcher.ts` each name the band's two.
- **The mod and the CLI are tested against the same fixtures** (`tests/fixtures/*.ts`,
  JSON after `export default`: a mod test imports only code): the command lines the
  mod and `hooks/hooks.json` run (`cli-forms.ts`), `route`'s output and the watcher's
  files. `tests/mod/world.ts` refuses a `cc-tty` command line that follows no
  form, `tests/test_contract.py` parses each form and compares what Python writes.
  A command line the mod runs, or a file it reads, changes there first.
  `tests/fixtures/bash-targets.ts` holds the cases of the places a command line
  writes, which the mod's `bash-targets.ts` and the CLI's `bash_targets.py` both
  give: a change to one of those twins, or to `shell`, `wrappers`, is made to the
  other, its case added in that fixture.

## Hard-won facts (verified on Ghostty 1.4.0 GTK, Claude Code 2.1)

macOS, from Ghostty's AppleScript docs (1.3+): the integration tests exercise these
on GitHub's macOS runners (opening tabs and windows, a split from outside a session,
`focus`, `close`), but none was tried on a desktop Mac: no
`+new-tab` / `+new-window` there, AppleScript instead (`new window` / `new tab in w` /
`split t direction right` `with configuration` a `new surface configuration` whose
`command` is set; `focus t`; `close t`; terminals have `id`, `name`,
`working directory`). Claude Code's `procStart` is not comparable to `ps lstart`, so
a live session's entry is checked against its process's age there (`ps -o etime=`):
a process younger than the entry's mtime got a dead session's pid.

macOS, observed on a GitHub-hosted runner (macOS 26, Ghostty 1.4.0): `ps -o comm=`
gives the executable's full path, spaces kept; `lstart` follows the locale unless
`LC_ALL=C`; a missing pid makes `ps -p` exit 1 with no output. Every AppleScript
inside `tell application "Ghostty"` starts Ghostty (windowless) when it is not
running, but one reading only `frontmost` or `running`; a Ghostty never launched since
its install is unknown to AppleScript (`-1728`). Hence the guard opening every script
but `OPEN_TABS`: `if application "Ghostty" is not running then return ""`.

Ghostty:

- `ghostty +new-tab -e CMD` and `ghostty +new-window -e CMD` run CMD. The D-Bus actions
  `new-tab` (`(tas)`: a surface id, then the arguments) and `new-window-command`
  (`as`) run a command only after a `-e` among their arguments, as the CLI sends it;
  without one they open the default shell.
- `+new-tab` opens the tab in the window of `--surface-id` (hex, as
  `GHOSTTY_SURFACE_ID`), whichever window has the focus; without the option, the
  `GHOSTTY_SURFACE_ID` of its own environment stands for it (from a terminal, the
  tab goes to that terminal's window), and with neither, the **focused** window
  takes it. The tab goes after the target window's selected tab (the default
  `window-new-tab-position = current`). A window opened with `+new-window` does not
  reliably get focus, hence the bootstrap script run as the new window's first tab.
- Each terminal gets `GHOSTTY_SURFACE_ID` (hex). D-Bus `present-surface` takes it as a
  `uint64`: `printf %u "$GHOSTTY_SURFACE_ID"`.
- **Tabs are lazy**: a tab's process starts only once the tab is shown. A new tab is
  selected as it opens, in a window with the focus or not; the next one opened before
  it starts hides it (of five D-Bus `new-tab`s in a row only the last started), and so
  does re-presenting the bootstrap surface between `+new-tab` calls. Give each new tab
  ~0.7 s.
- No config option disables the laziness, and no D-Bus action switches tabs. Per-window
  objects `/com/mitchellh/ghostty/window/N` expose `new-tab`, `close-tab`, `close`,
  splits… (`close` with no running process closes without confirmation).
- A second Ghostty instance via `--class=…`, launched from a Claude Bash tool, gets no
  D-Bus name: dead end for targeting a window.
- A window's title is its focused tab's focused pane's: AT-SPI's active frame names
  the terminal that has the keyboard. Over the accessibility bus, the frames' names
  and states take under a millisecond; every tab, walked down to with `GetChildren`
  and `GetRole`, about 40 ms with 4 windows and 13 tabs, 140 ms for a process's first
  read.
- Never call `org.a11y.atspi.Cache.GetItems`: the cache also holds a closed tab's page
  that something keeps alive, and libadwaita (1.9.1,
  `adw_tab_page_accessible_get_accessible_parent`) takes a reference on its missing
  parent, two `g_object_ref` criticals in Ghostty's journal a call. No window leads to
  such a page.
- A tab bar has two tab lists, the pinned tabs' (empty) then the others', and a window
  with one tab shows none.
- Never use libatspi (PyGObject's `Atspi`): it opens a direct connection to every
  application it meets, which at-spi2-core before 2.62 (Ubuntu 26.04 ships 2.60)
  never releases. Each client process leaves 3 pidfds and a main-loop source in
  gnome-shell and every GTK3 app, and gnome-shell, iterating every frame, ends up
  at 100 % of a core. Ask the bus for apps' pids (`GetConnectionUnixProcessID`) and
  call Ghostty alone; GTK4 refuses direct connections.
- The accessibility bus's address (`org.a11y.Bus` `GetAddress` on the session bus)
  is `unix:path=$XDG_RUNTIME_DIR/at-spi/bus` followed by the launcher's `$DISPLAY`,
  its `:` made `_` (at-spi2-core 2.60, `bus/at-spi-bus-launcher.c`): `bus` when the
  launcher started without `DISPLAY`, as it does at a GNOME Wayland login, `bus_0`
  under `DISPLAY=:0`, as after `systemctl --user restart at-spi-dbus-bus.service`.
  An `at-spi-bus-launcher` that another session bus activates in the same runtime
  directory with the same `DISPLAY` binds that path over the desktop's socket and
  removes the file as it stops: the desktop's bus runs on, out of reach of every
  process not yet connected to it (`a11y.unreachable` tells it). Logging in again
  mends it; so does restarting `at-spi-dbus-bus.service`, a new bus on a new socket,
  but Ghostty (GTK4) stays on the old one, even for its new windows, until it is
  started again.
- GNOME's idle time: `org.gnome.Mutter.IdleMonitor` `GetIdletime` on
  `/org/gnome/Mutter/IdleMonitor/Core` (ms, keyboard and mouse, Wayland too). A tty's
  atime is no substitute: the kernel updates it at most every few seconds.
- D-Bus `reload-config` re-reads included files, and the next `split-*` runs the new
  `command` (through `/bin/sh -c`). It also takes a `config-file` line added to the
  main config while Ghostty runs: `setup` needs no restart (the split integration
  test adds it through the `SessionStart` hook, then splits). AT-SPI lists
  Ghostty's windows (frames, with an ACTIVE state) in the order of the `window/N`
  objects, and their tabs in order.

Claude Code:

- `<config>/sessions/<pid>.json` lists live sessions (`sessionId`, `cwd`, `procStart`,
  `kind`, `name`). Claude **deletes the entry when killed**, so it cannot tell which
  sessions died; it only tells which ones are still running.
- Hook processes inherit `CLAUDE_PID`, `CLAUDE_CODE_ENTRYPOINT` (`cli` interactive,
  `sdk-cli` for `claude -p`), `CLAUDE_CONFIG_DIR`, `GHOSTTY_SURFACE_ID`, `TERM_PROGRAM`.
- Transcript entries carry `cwd` and `entrypoint`; titles come from `custom-title`
  (`customTitle`) then `ai-title` (`aiTitle`) entries.
- Without `CLAUDE_CONFIG_DIR`, the account state is `~/.claude.json` (outside
  `~/.claude`); with it, `<dir>/.claude.json`. Email: `oauthAccount.emailAddress`.
- A killed process leaves its transcript `.jsonl` written at the kill instant: the
  basis of the hook-less `--scan` mode.
- `SessionEnd` reasons `clear`, `resume` (`/resume` to another conversation),
  `logout`, `prompt_input_exit` are deliberate exits; `other` covers signals and
  stays restorable, alone: any other reason counts as deliberate.
- Live session entries also carry `name` (the `/rename` or `--name` value). `claude
  --name X` starts a named session. `/proc/<pid>/environ` of a session gives its
  `GHOSTTY_SURFACE_ID`, i.e. its tab.
- A conversation Claude Code moves to the background runs in a daemon's `bg` job
  under a new session id (`kind: "bg"`, `jobId`); the tab keeps its own entry, whose
  `parkedJobId` names the job, and a stale copy of the conversation. The job's hooks
  get the daemon's environment: the `GHOSTTY_SURFACE_ID` of whichever tab started
  the daemon, without `TERM_PROGRAM`. Nothing on disk links the two once they die,
  hence `registry.note_parked`.
- A mod hears `session.state` (`busy`, `waiting` with `waitingFor`, `idle`) on each
  change; a session starts `idle` without the event. `prompt.edit` fires on each key
  typed in the prompt box, `$.prompt.read()` gives the draft.
- The mod test kit (Claude Code 2.1.337) raises no `ui.key`: a test reaches the
  walking keys through `$.prompt.edit` (the keypad's digits), the band's buttons
  (the same `walk`) and the pure `walkStep` and `takesKeys`.
- A mod's `$.session.send({ to: { sessionId } })` delivers a message to another local
  session, as SendMessage does, of its own `CLAUDE_CONFIG_DIR` only: one of another
  config dir is "no live session on this machine has id …". Every session listens on
  `$XDG_RUNTIME_DIR/cc-socks/<pid>.sock`, one folder for every config dir, and a send
  to `uds:<that path>` (a received `from` address) reaches it: hence `cc-tty
  address`, tried once the id fails (Claude Code 2.1.337). The receiver's
  `session.receive` reads the message with the origin `{ kind: 'peer', plugin }`, the
  plugin's name being the sender's claim, and its text inside an envelope: `Another
  Claude session sent a message:`, then `<cross-session-message from=… from-plugin=…>`
  around the text sent.
- A mod's `$.tool.check` is a query: rules, mode and settings, no `PreToolUse` hook, no
  classifier. In auto mode it answers `ask` for a command no rule allows, a read
  inside the working directories included, and a tool's `tool.check` answering that
  `ask` goes to auto mode's classifier, no dialog (verified in a live session,
  Claude Code 2.1.337). Its `$.tool.call` raises `classic.PreToolUse` and the plugin's other
  hooks (`next.origin.plugin` names the caller), and opens no dialog: per the API docs
  every ask on it becomes an allow and deny rules do not cover it, while `claude
  plugin test` refuses an ask nobody answers (verified there, not in a live session).
  In a live session (Claude Code 2.1.337), a `PreToolUse` settings or plugin hook on
  `Bash` sees a plugin's `$.tool.call` of Bash and its refusal comes back as `{ deny }`;
  a `tool.run` hook answering such a call must give Bash's output shape (`stdout`,
  `stderr`, `interrupted`), else the call comes back as an error, which `claude plugin
  test` does not check; Bash refuses a standalone foreground `sleep` before any hook.
- A mod's `$.process.run` starts its process in the session's process group, the
  terminal's foreground one (Claude Code 2.1.337). An interactive shell started from
  there (`$SHELL -i`) takes the terminal (`TIOCSPGRP`), and one finding another holds
  it sends `SIGTTIN` to its whole group: the session stops as if suspended. Hence
  `start_new_session` for the account probe.
- An organization's security mod (`cc-plugin-sec-default`, unless its policy sets
  `allowModsToOverrideDenyRules`) holds Claude Code's `ask` over a person's plugin
  that loosened it at `tool.check`: run_in_terminal's allow, from Bash's, became a
  dialog on every call, in auto mode too, its "always allow" not kept (Claude Code
  2.1.340). A hook's own `ask` is a person's too (`ToolCheckResult.plugin`): no
  classifier settles it. Only an `ask` handed up as heard goes to the mode's decider.
- `$.ui.ask` takes four choices at most: with five it rejects and shows nothing, as a
  dismissed question does (`claude plugin test`, 2.1.353).
- `$.model.fork` from a `tool.call` hook reads the running turn's prompt, the first
  turn of a session included, in about 1.5 s on haiku (`claude -p`, 2.1.353).
- `$.ui.ask` rejects at once, nothing shown, when the question, a label or a description
  passes about 2,000 characters: `no answer (<tool_use_error>InputValidationError: …)`
  (live session, 2.1.357; `claude plugin test` checks no length, `world.ts` does).
- `$.ui.ask` resolves to the label picked or to the text typed under "Other", and
  rejects when dismissed.

Codex (0.179.0):

- A tab's title is `[spinner] [name | ]project` by default, the items joined with ` | `:
  idle, `api2 | api`; working, `⠹ api2 | api`. The name is cut to 48 characters and the
  project to 24, `...` included. The project is the root folder of the git working tree
  (a linked worktree's own), else the current folder. After the first prompt the name
  shown is one made from it that no file tells (`session_index.jsonl` gets only the
  names set and Codex's own titles).
- `thread/start` writes no rollout; a name or a turn does, at
  `sessions/YYYY/MM/DD/rollout-<local time>-<id>.jsonl` (or `.jsonl.zst`). Resuming a
  conversation without one fails (`no rollout found for thread id`).
- The daemon keeps the conversations of a terminal that went. `codex --remote unix://
  resume <id>` attaches to one again, while `--no-daemon resume <id>` finds it "open in
  another app". A client told `--remote unix://` does not start the daemon: `codex
  app-server daemon start` does, and returns 0 when it already runs.
- A client given a configuration of its own (`-c`, `--profile`, `--disable`, `--oss`,
  `--strict-config`, `--dangerously-bypass-hook-trust`) runs a server of its own, unless
  told `--remote unix://`, and its hooks then run under the client, not the daemon; `-m`,
  `-s`, `-a`, `-C` and `--search` stay on the shared daemon.

Multi-account (claude-switch): its `claude` wrapper (`~/.claude-switch/bin/claude`)
picks `CLAUDE_CONFIG_DIR` from the cwd when the variable is unset, unless
`CLAUDE_ACC_RUN_DEFAULT=1`; resume commands for default-account sessions set it, so
they land on `~/.claude`. In a terminal, though, the account comes from the prompt
hook `claude-acc init` installs, and the `claude` first on `PATH` is the real binary:
a tab's shell (`-lc`, no startup files, no prompt) ran it on `~/.claude`, hence
`accounts.py` and the wrapper in `claude.executable()`.
