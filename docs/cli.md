# Command line reference

The plugin runs `scripts/cc-tty` from its own folder. To use the CLI from a shell,
install it with `uv tool install cc-tty` (or `pipx install cc-tty`). Each
command has `--help`; `cc-tty --version` prints the version. Without the CLI on
your `PATH`, ask Claude: the plugin's skills run these commands for you
([In Claude Code](#in-claude-code)).

The commands cover every Claude account at once (work and personal side by side,
each its own `CLAUDE_CONFIG_DIR`): each session is listed, opened and restored under
its own account.

The commands below come in the order of `cc-tty --help`. A session is named by
its name (as `ps` shows it), its id or an id prefix; a command tab by its name, with
or without its `▶ `.

## Sessions

### `codex`

Launch the shared Codex CLI directly in a Ghostty tab with the cc-tty plugin
installed and selected in `/statusline`. Trust its activity hooks. Use matching
versions of the shell CLI and the plugin. Tested with Codex 0.178.0.
Requires Ghostty 1.4 or newer for terminal identification on macOS.

```sh
cc-tty codex
cc-tty codex --keys resume --last
cc-tty ps --json
cc-tty focus codex_UUID
```

Put `--keys` first to enable [keyboard navigation](band.md#codex-keyboard-navigation).
Omit it to keep native Codex editing. Explicit `--remote` and `--no-daemon`
launches bypass navigation.

Use a full ID from the list when two tabs share a repository. The launcher
starts the local daemon if needed and connects over its Unix socket. It
preserves the Codex profile and passes through options such as
`--profile lab -c model=...`. The launcher reads the status line
fields from the named profile or base Codex config, falling back to the
default layout. On Python 3.9 and 3.10 it recognizes ordinary lists in
the `[tui]` section. You can override the fields on the command line.
For example,
`cc-tty codex --keys resume --last -c 'tui.status_line=["context-remaining"]'`
keeps your chosen field. The launcher writes no configuration file. Changing
the items during the session or replacing the provider prevents verification.
Explicit `--remote` and `--no-daemon` options
pass through without this shared navigation path. A tab opened by typing `codex` is listed,
focused and closed like any other, and a crash [restores it](#codex-tabs): the launcher
adds the keyboard navigation, and follows a `/new` or a `/resume` made in the tab.

### `ps`

```sh
cc-tty ps                         # running sessions and command tabs
cc-tty ps --repo /work/api --json # only one repository's, as JSON
cc-tty ps --account example.com   # only one Claude account's (email match)
```

```
   NAME          AGENT   ACCOUNT           STATE    TERMINAL  PID    SESSION             WHERE
*  api           claude  user@example.com  working  yes       48213  3f2a9c1e            api
   api2          codex   -                 working  yes       48655  codex_0199f3a2-7b1  api
   web           claude  user@example.com  waiting  yes       48377  9b04d2aa            web
   docs          claude  user@example.com  done     yes       49120  c71e5f03            docs/site
   ▶ api-server  -       -                 -        yes       48290  command             api
```

`*` marks the session that ran the command. AGENT is `claude` or `codex` (`kind` with
`--json`): the band and `waiting` show the names alone. STATE is `working`, `waiting` (a question
or a permission to answer) or `done` (its turn is over), `-` for a session that has
reported none since the plugin loaded in it, for a Codex tab whose conversation is not
known or whose hooks are not trusted, and for command tabs. WHERE is the
repository, and the directory inside it.

Claude and Codex sessions share [one list of names](how-it-works.md#one-list-of-names):
a Codex started by typing `codex` is listed too, as soon as it runs, under its
repository's name or the next free number (`api2`). Codex IDs start with `codex_`.
Until its conversation is known, a tab's ID is made from its process
(`codex_tab-…`). Use the full ID from `ps --json` if a name or prefix matches
several tabs.

### `focus`

```sh
cc-tty focus api2                 # bring a session's tab to the front (name or id)
cc-tty focus api-server           # ... or a command tab's
```

### `waiting`

The sessions waiting for you, the band's walks and the automatic switches
([the band](band.md)).

```sh
cc-tty waiting                    # paused or not, the watcher, the queue
cc-tty waiting status             # ... the same
cc-tty waiting pause 2h           # no automatic switch for two hours
cc-tty waiting pause              # ... for an hour; 30 (minutes), 90s, 30m, 2h, 1d
cc-tty waiting resume             # switch again, ending either pause
cc-tty waiting back               # to the session before in the band's list
cc-tty waiting forward api        # to the session after api
cc-tty waiting forward --pause    # ... and pause the switches, as a walk does
cc-tty waiting log                # what the watcher decided lately, and why
cc-tty waiting log --full         # ... home paths and terminal titles unmasked
cc-tty waiting reload             # every session with the band reloads its plugins (development install)
```

```
$ cc-tty waiting
Paused until 10:42: you walked the band yourself (`waiting resume` to switch again now).
Watching.
  web: waits for your answer since 10:29
  docs: done since 10:31
```

`waiting log` prints the last 40 lines of the watcher's log:

```
10:29:12 watcher 0.8.0 started
10:31:40 announce waiting switch to web
10:31:45 switched to web
10:32:02 answered web: back to api
10:33:10 announce done switch to docs
10:33:12 call off the switch to docs: keyboard or mouse input
```

A walk (`back` or `forward` with `--pause`, or the keys and buttons of a band shown
all the time, with `auto_switch` on) pauses the switches until 10 minutes after the
last step.

### `next`

```sh
cc-tty next                       # the session waiting longest: a question first
```

`next` brings to the front the tab of the session that has waited longest for an
answer, else the one whose turn ended first, and marks it visited: the next call goes
to the one after. With the CLI installed, bind it to a desktop keyboard shortcut
(GNOME: Settings, Keyboard, Custom Shortcuts): Ghostty's own keybindings cannot run a
command.

### `close`

```sh
cc-tty close api2                 # close its tab; not offered by restore afterwards
cc-tty close api2 --keep-shell    # stop the session only, keep the tab and its shell
```

A session closes by its name whichever its agent. Closing a Codex tab of the shared
daemon ends that tab and its client: the daemon and its other clients go on, and so
does a turn at work in the conversation, which `close` then says. Codex cannot close
the tab it runs in, nor one that might be: a tab of the same repository, or of an
unknown conversation, when cc-tty cannot tell which tab the command comes from.

## Opening tabs and panes

Every tab and pane cc-tty opens, Claude or command, is remembered and restored
after a crash; a command that ended by itself (or with Ctrl-C) is not restarted.
`--run` runs a shell command instead of Claude; `--name` names the session, or the
tab (`▶ logs`), which `ps`, `focus` and `close` then know it by.

A new Claude session opened from one with Remote Control on starts with Remote Control
on too (`claude --remote-control=<name>`), under its own name: the session handing it a
task (`--handed-over-by`), else the Claude session the command runs in. Remote Control
is on while that session's entry in Claude Code's live sessions names its bridge
(`bridgeSessionId`), which turns null once it is turned off. A tab or pane running a
command, or one opened outside any Claude session, is left as it is.

Where the terminal cannot be driven (Ghostty on Linux: no `ghostty` or `gdbus`; on macOS:
no `osascript` or Ghostty.app), `open-tab`, `open-tabs` and `split` open nothing and record nothing:
they exit 1 with one line on stderr naming what is missing. `--dry-run` prints the
commands they would run, terminal or not.

### `codex-shell`

cc-tty names a Codex typed by hand once it runs. To have its tab show the name from
the start, whatever `tui.terminal_title` says, add this line to `~/.bashrc` or
`~/.zshrc` and start a fresh interactive shell.

```sh
eval "$(cc-tty codex-shell)"
```

Check that `type codex` reports a function, then run `codex` or `codex --no-daemon`
in a project subdirectory. The function uses `cc-tty codex-shell --launch` to name
the conversation after the repository (otherwise the current directory), or the
first free number after it across Claude and Codex, and keeps the mode you typed: a
plain `codex` stays on Codex's shared daemon, which it starts if needed, and
`codex-shell --launch --no-daemon` runs a server of its own. The title is set for that launch only.
Check it and `cc-tty ps` from another tab.

Other arguments, non-interactive calls and calls outside Ghostty go directly to
Codex. Use `command codex` to bypass the function. To uninstall, delete the
line and start a fresh shell, or run `unset -f codex` and `unset CC_TTY_CODEX_SHELL`
in the current one.

### `open-tab`

```sh
cc-tty open-tab /work/api --prompt "fix the login test"   # new tab, session "api"
cc-tty open-tab /work/api --name api-review      # ... named api-review
cc-tty open-tab /work/api --dry-run              # print the tab's command only
cc-tty open-tab /work/api --run "npm run dev"    # a tab running a command
cc-tty open-tab /work/api --agent codex --prompt "fix the login test"
cc-tty open-tab /work/api --window               # ... in a new window
```

When called from Codex, cc-tty looks up the current thread to open the tab
in its Ghostty window. With an untracked shared Codex server on Linux, it
uses the only interactive Codex client in the calling directory if there is
one. Otherwise Ghostty chooses the focused window. Run the command from
the original directory and pass the destination as an argument. For reliable
targeting with several clients in one directory, use [`cc-tty codex`](#codex)
with the cc-tty status line.

Sessions default to Claude Code. Choose `--agent codex` to launch Codex CLI
(tested with 0.178.0). cc-tty finds `codex` on your `PATH` before opening the tab
and also resolves `node` there for the npm launcher. It keeps your `CODEX_HOME` (default `~/.codex`). It uses `codex --no-daemon` so
the session's hooks belong to that tab. Use the same flag when starting Codex
by hand. Fresh sessions use the local app server to create and name a thread
before resuming its UUID with a spinner and thread name in the title. This
changes no global settings. If naming fails, follow the recovery command
in the tab to resume the known UUID or launch manually. A restored tab keeps the name it had.

Use `--prompt=--example` for a prompt starting with a dash. The launcher passes it
as one argument after `--` and clears it from the private run record at startup.
A tab that never starts can retain its pending prompt until cleanup. `--dry-run`
shows the command with the Codex prompt omitted and records nothing. Codex tabs
ignore Claude account pins and Remote Control. `--handed-over-by` is for Claude.
Omit `--agent` with `--run`.

With panes, `open-tab` returns once the tab and all its panes are open:

```sh
cc-tty open-tab /work/api --pane-run "npm run dev" --pane-name api-server
cc-tty open-tab /work/api --pane-run "npm run dev" --pane-name api-server \
  --pane-run "npm test -- --watch" --pane-name api-tests --pane-direction down
cc-tty open-tab /work/api --pane-run "npm run dev" --pane-direction left \
  --pane-beside tab --pane-run "npm test -- --watch" --pane-direction right
```

The first opens a session tab, then a pane on its right running the command. The
`--pane-*` options after a `--pane-run` are that pane's, and a missing one is the
previous pane's: right (`--pane-direction`), beside the previous pane
(`--pane-beside previous`). In the third, both panes split the tab's Claude
(`--pane-beside tab`), one on each side; `--pane-beside` also takes an earlier pane's
name.

```sh
cc-tty open-tab /work/api --prompt "…" --handed-over-by <session id>
cc-tty open-tab /work/api --prompt "…" --handed-over-by <session id> --parent-in-name
```

`--handed-over-by` names the session that hands the task over: the one the new
session's `report_back` delivers to. The mod passes it for a hand-over. Without
`--name`, the new session is named after its repository, as any other. With
`--parent-in-name`, which the mod adds when the `parent_in_name`
[option](configuration.md#plugin-options) is on, that session's name goes first
(`web > api`) when it is running on another repository; on the same repository, a
worktree of it included, the new one takes the repository's name alone.
`--parent-in-name` without `--handed-over-by` is refused.

### `open-tabs`

```sh
cc-tty open-tabs plan.json             # several tabs from a JSON plan (- for stdin)
cc-tty open-tabs plan.json --agent codex  # default for session tabs
cc-tty open-tabs plan.json --dry-run   # print the commands only
```

A plan is a list of tabs, or `{"window": true, "tabs": [...]}` to open them in a new
window:

```json
[
  {"dir": "/work/api", "panes": [{"run": "npm run dev", "name": "api-server"}]},
  {"dir": "/work/web", "prompt": "fix the login test",
   "panes": [{"run": "npm run dev", "name": "web-server"},
             {"run": "npm test -- --watch", "name": "web-tests", "direction": "down"}]}
]
```

Set `"agent": "codex"` or `"agent": "claude"` on a session tab to override
the plan default. Command tabs ignore the plan default and cannot set their
own agent. An invalid agent or missing Codex executable stops the entire plan
before any tab opens.

A tab takes `dir` (default `.`), and optionally `name`, `prompt` or `run`, as
`open-tab` does; a pane takes `run`, and optionally `name`, `direction` and `beside`
(`tab`, `previous` or an earlier pane's name), as the `--pane-*` options. The whole
plan is checked before anything opens. Each tab opens complete with its panes before
the next, and the focus comes back to the terminal that ran `open-tabs` once all is
open. Each split halves the terminal it splits; after the last pane of a tab,
cc-tty evens its panes out on macOS (AppleScript `perform action
"equalize_splits"`). Ghostty's D-Bus offers no such action on Linux.

### `split`

```sh
cc-tty split right /work/api      # a new session in a pane right of this one
cc-tty split down                 # ... below it, in the current directory
cc-tty split left /work/web --prompt "review the diff"   # left, with a first prompt
cc-tty split up --dry-run         # ... above it; print the command only
cc-tty split down --run "docker compose logs -f" --name logs   # a command
```

On Linux, `split` needs one `config-file` include line in Ghostty's config, which
`setup` adds: the plugin runs it as each session starts in Ghostty. See
[how it works](how-it-works.md#linux).

## Restoring

`list` shows the interrupted sessions `restore` would reopen; both take the same
options. See [how restoring works](how-it-works.md#remembering-sessions) for what
counts as interrupted and for `--scan`.

### Codex tabs

Codex tabs come back with Claude's, in the same windows and order, whether they were
opened by cc-tty or by typing `codex`, with the
[Codex hooks](../README.md#optional-codex-cli-tracking) or without (tested with Codex
0.179.0). Each resumes its own conversation, by its ID, in its directory, on its
`CODEX_HOME`, under the name it had, and as it was started:

- on Codex's shared daemon, with `codex --remote unix://`, the title showing the name.
  `restore` starts the daemon first when it does not run; if it does not start, the tab
  is resumed with `--no-daemon` and `restore` says so;
- with `--no-daemon`, on a server of its own. So is a Codex given a configuration of its
  own (`-c`, `--profile`), which is not on the daemon either, and a tab recorded
  by a version of cc-tty that did not note how Codex ran.

A name taken since by a running session is replaced by the next free number, unless
you chose it. A conversation open in another tab is not opened again; one only the
daemon still holds is. A Codex tab gone while Ghostty still runs was closed: use
`--closed`. For an uncertain exit (no Ghostty process recorded), select the full
`codex_…` ID explicitly.

A tab that cannot be resumed is skipped, with its name and the reason, and the others
reopen (`--closed` alone passes over an empty Codex tab to the last one closed with
something to resume):

- `its Codex conversation was never known`: [cc-tty never guesses](how-it-works.md#one-list-of-names)
  which conversation a tab shows. That of a new conversation on a server of its own
  (`--no-daemon`, `-c`, `--profile`) is known from the hooks alone. `codex resume` in the tab's directory lists them;
- `no turn was ever taken in its Codex conversation, or its file is not in …`: Codex
  keeps a conversation from its first turn on, and one of a server elsewhere
  (`--remote ws://…`) is kept there;
- `no matching file of its Codex conversation in …`: recover the conversation's file
  under `CODEX_HOME/sessions` from a backup before retrying.

If Codex or its Node runtime is missing, restore the executable on `PATH`. cc-tty never
retries the launch prompt or picks the latest Codex conversation. After a `/new` or a
`/resume` that cc-tty [cannot follow](how-it-works.md#one-list-of-names), the tab comes
back on the conversation it was known by.

For `--run`, the hook links the
thread to the launcher when it can verify the process ancestry. On older
installations cc-tty checks for a recorded thread in the same Ghostty
process and surface during the command's lifetime. When the surface and lifetime match
but process data is incomplete, automatic restore skips the ambiguous
command and prints its full `run:…` key. Inspect it with
`cc-tty restore --dry-run run:…`. To run that original command again,
including its arguments, select the full key with `cc-tty restore run:…`.
Use `--closed` as well for a deliberately closed command. If that command
may have hosted a thread with no recorded end, cc-tty offers the thread
under `--closed` and leaves it out of automatic crash recovery.
A command that went on for more than 10 seconds after you left the Codex it ran, or
whose Codex took no turn, comes back itself.
An untracked shell tab with no recorded overlap remains an ordinary command.

A resumed conversation can also take until the next prompt to appear in
`ps`. Its live launcher prevents a second restore in the meantime.
`--scan` only searches Claude transcripts. Codex summaries show time only.

### `list`

```sh
cc-tty list                       # interrupted sessions of the last batch
cc-tty list --all                 # every interrupted session of the last 24 hours
cc-tty list --since 168           # the last batch of the week
cc-tty list --repo . --all        # every interrupted session of this repository
cc-tty list --account example.com # only sessions of a Claude account (email match)
cc-tty list --closed              # the last tab, window or session closed on purpose
cc-tty list --closed --all        # every one closed on purpose in the last 24 hours
cc-tty list --scan                # sessions started before the plugin was installed
cc-tty list --scan --config-dir /work/.claude-work   # also scan this config dir
cc-tty list --summary             # where each stopped: last activity, prompt, reply
cc-tty list --no-summary          # never where each stopped
cc-tty list --json                # as JSON
```

```
$ cc-tty list --summary
2026-12-05 18:47  claude  3f2a9c1e-5b7d-4e21-9a0c-2d6f8e1b4c37  user@example.com  api  /work/api
    last active: 2026-12-05 18:47 (15 h ago)
    asked: add a retry to the upload client
    replied: The upload client retries three times, with a growing delay.
2026-12-05 18:47  claude  9b04d2aa-71c3-4f5e-b2d8-6a9e0c3f5d12  user@example.com  web  /work/web
    last active: 2026-12-05 17:02 (16 h ago)
    asked: why does the login test fail on CI?
```

Each line gives when the session was interrupted, its agent, id, account, title and
directory. `list` and `restore` tell where each session stopped (last activity, last
prompt, Claude's last text) when even the latest one stopped working over an hour
ago: back the next day rather than after a crash. `--summary` and `--no-summary`
force it. Run by Claude (`CLAUDECODE=1`), they leave out the prompt and the text of
the sessions of another account than its own (`CLAUDE_CONFIG_DIR`).

### `restore`

```sh
cc-tty restore                    # reopen the last batch as tabs, in their windows
cc-tty restore api web            # only the sessions named api and web
cc-tty restore --repo /work/api   # only that repository's (worktrees included): its last batch
cc-tty restore --account example.com   # only sessions of a Claude account
cc-tty restore --all              # every interrupted session of the last 24 hours
cc-tty restore --since 72 --all   # ... of the last 72 hours
cc-tty restore --closed           # reopen the last tab, window or session closed on purpose
cc-tty restore --scan --summary   # from transcripts, telling where each stopped
cc-tty restore --scan --config-dir /work/.claude-work
cc-tty restore --no-summary       # never where each stopped
cc-tty restore --target current-window  # all in the current window
cc-tty restore --target new-window      # all in new windows
cc-tty restore --target print     # print the commands to run them in tabs yourself
cc-tty restore --dry-run          # print the commands only
```

Sessions named on the command line (the name `list` shows, a command tab's with or
without its `▶ `, else an id, or an id prefix of 4 characters or more) are looked for
in the whole `--since` window, not only in the last batch, and come back in their
windows and tab order. Write the names together, before or after the options. A name
that matches nothing reopens nothing: `list` and `restore` exit 1. Two sessions with
the same title both match; an id tells them apart.

`--config-dir` (repeatable) adds a Claude config dir to scan with `--scan`, besides
`~/.claude`, the current `CLAUDE_CONFIG_DIR`, claude-switch's accounts and
`CC_TTY_CONFIG_DIRS` ([configuration](configuration.md#environment-variables)).
Where the terminal cannot be driven (Ghostty on Linux: no `ghostty` or `gdbus`; on macOS:
no `osascript` or Ghostty.app), `restore` prints the commands as `--target print` does; from another terminal, with
Ghostty installed, it opens Ghostty windows.

## Checking the setup

### `doctor`

```sh
cc-tty doctor         # the terminal, Claude Code, accounts, the watcher and the mod
cc-tty doctor --full  # ... home paths and emails unmasked
```

```
[ok  ] ghostty            /usr/bin/ghostty, version 1.4.0
[ok  ] gdbus              /usr/bin/gdbus
[ok  ] Ghostty on D-Bus   com.mitchellh.ghostty
[ok  ] accessibility bus  2 Ghostty window(s)
[ok  ] panes (split)      Ghostty includes cc-tty's pane config
[ok  ] inside a supported terminal     yes
[ok  ] claude             ~/.local/bin/claude
[ok  ] Claude Code        2.1.337
[ok  ] config ~/.claude   u…@e….com, 4 running session(s)
[ok  ] hook records       37 under ~/.local/state/cc-tty/sessions, last start 2026-12-06 09:12
[ok  ] idle time          idle for 0 s
[ok  ] watcher            running, version 0.8.0
[ok  ] mod                4 of 4 report their state
[ok  ] tabs               4 of 4 sessions matched a tab
[ok  ] versions           0.8.0, as the running sessions' plugin
[ok  ] CLI                ~/.local/bin/cc-tty, version 0.8.0, as this one
```

`doctor` checks, read-only: Ghostty (its version, D-Bus and the accessibility bus on
Linux, Ghostty.app and AppleScript on macOS), the pane include, which `claude` new
tabs run and its version, the Claude accounts, the hook records, the idle time
`auto_switch` needs, whether the watcher runs and at which version, whether the mod
reports the sessions' states, how many sessions it matched to a Ghostty tab by their
title (naming the others), whether the running sessions' plugin is this
cc-tty's version, and whether the `cc-tty` on your `PATH` is too: updating the plugin
leaves the CLI as it was. It exits 1 on a `FAIL` only. Each warning and failure is in
[troubleshooting](troubleshooting.md#what-doctor-reports).

`doctor` and `waiting log` print what an issue needs: by default, the home directory
shows as `~`, an email as `j…@e….com`, a `login@host` terminal title as `…@…`, so
their output can be pasted as is. `--full` prints them raw; the log file itself is
kept raw.

### `setup`

```sh
cc-tty setup          # Linux: let split open panes (one include line in Ghostty's config)
```

`setup` prepares the terminal for cc-tty, safe to run again; the plugin's
session-start hook runs it in every session started in Ghostty, so you rarely need
it. On Linux, it adds the include line (`split` reloads Ghostty's config itself: no
restart) and empties the `command` an interrupted split left in the pane config. On
macOS there is nothing to set up.

## In Claude Code

The plugin's skills turn plain requests into these commands; each is also a slash
command (`/cc-tty:<skill> [arguments]`).

| Skill | Asked as | Runs |
| --- | --- | --- |
| `restore` | "my PC crashed, bring back everything I had open" | `list`, then `restore` |
| `tab` | "open project `<project>` in a new tab", "new window for web", "run npm run dev in a tab" | `open-tab`, `--window` for a window (finds the project's directory) |
| `split` | "run the app in a pane on the right", "run the tests below" | `split --run` (works out the project's run command) |
| `sessions` | "what's running in my tabs", "go to the api tab", "which session waits for me?", "pause the automatic switches", "close the dev server" | `ps`, `focus`, `next`, `waiting`, `close` |
| `doctor` | "cc-tty doesn't work", "set up panes" | `doctor`, `setup` |

## Internal

The plugin's own commands, run by its hooks, its mod and the launcher of its tabs.
`cc-tty --help` leaves them out (each keeps its own `--help`), and they may change
in any release: do not build on them.

- `hook codex` reads Codex SessionStart and SessionEnd events from standard input.
- `hook`: the plugin's hooks (`hook session-start`, `hook stop`, `hook session-end`);
- `route`: the mod finding a repository's sessions;
- `roots`: the mod finding the repository of each path a command names
  (`roots PATH…` prints a JSON list);
- `address`: the socket of a live session, which the mod sends a task or a report to
  when Claude Code cannot reach that session by its id (one of another account);
- `start-turn`: the mod giving a task to the Codex conversation an open tab shows
  (`start-turn SESSION --prompt=TEXT` prints the turn the daemon started);
- `signal`: the mod recording whether a session works or waits
  (`signal working`, `signal waiting`, `signal done`, with `--session`, `--bell`,
  `--unless-focused` (no bell when the session's terminal has the keyboard),
  `--notify`, `--auto-switch`, `--delay`, `--order`, `--hand-over`, the options
  the Codex sessions follow too);
- `watch`: the watcher behind the band, started by the mod or Codex's hooks and footer (`watch --wait SECONDS`
  to wait for a running one to step down);
- `auto-name`: the name the mod gives a new session (`auto-name --directory DIR`);
- `statusline`: the local MCP server for the Codex session band;
- `focus-id`: focus a unique session by exact ID and process ID from the Codex sessions skill;
- `exec-run`: the launcher of a tab cc-tty opened (`exec-run RUN_ID`);
- `settle`: recording the tabs closed in a running terminal, run as a tab ends;
- `tidy`: the hooks recording, in the background and at most once a minute, how the
  sessions and tabs no hook saw end did (`tidy --prune`, as a session starts, also
  drops the records too old to restore);
- `snapshot`: the hooks recording where each session's tab is (`snapshot --show`
  prints the last one);
- the mod's band, actions `waiting --help` leaves out too: `waiting cancel WHY`,
  `waiting id SESSION`, `waiting to SESSION --from SESSION --answer`,
  `waiting start --order ORDER --session SESSION --notify SETTING --auto-switch
  SETTING --delay SECONDS --hand-over MODE`, `waiting where`.
