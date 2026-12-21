# <img src="https://raw.githubusercontent.com/Toilal/cc-tty/develop/plugin/icon.png" alt="" width="40" align="top"> [cc-tty](https://toilal.github.io/cc-tty/)

**Your Claude Code sessions, at home in your terminal.** [Ghostty](https://ghostty.org) is the reference terminal.

[![PyPI](https://img.shields.io/pypi/v/cc-tty?cacheSeconds=3600)](https://pypi.org/project/cc-tty/)
[![Python](https://img.shields.io/pypi/pyversions/cc-tty?cacheSeconds=3600)](https://pypi.org/project/cc-tty/)
[![CI](https://github.com/Toilal/cc-tty/actions/workflows/ci.yml/badge.svg?branch=develop)](https://github.com/Toilal/cc-tty/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/Toilal/cc-tty/blob/main/LICENSE)

[![cc-tty at work: one prompt opens every tab, a task goes to its repository's session, Ctrl and the arrows walk the sessions](https://toilal.github.io/cc-tty/media/cc-tty-demo.gif)](https://toilal.github.io/cc-tty/)

*One prompt opens every tab; a task goes to its repository's session; Ctrl and the
arrows walk the sessions, follow those at work and answer the one that asks
([MP4](https://toilal.github.io/cc-tty/media/cc-tty-demo.mp4)).*

You run a dozen Claude Code sessions in your terminal, one per tab, one per repository, all
at work at once. Which one is asking you something? Which one is done? cc-tty
lists them all under your prompt, a dot each in its state's color, and takes you to
the one that needs you in one key. Each session stays on its own repository, tabs and
dev servers open from one prompt, and when the terminal crashes, they all come back.

*An unofficial plugin, not affiliated with the Ghostty project.*

## Supported terminals

| Terminal | Linux | macOS | Windows |
| --- | --- | --- | --- |
| [Ghostty](https://ghostty.org) (the reference) | ✅ 1.4+ (GTK), through D-Bus | ✅ 1.3+, through AppleScript | – |

cc-tty drives the terminal through one backend per terminal and platform. The
[backend interface](https://github.com/Toilal/cc-tty/blob/main/plugin/src/cc_tty/terminals/__init__.py)
is open to others (GNOME Terminal, Windows Terminal…), and contributions are welcome.
Outside a supported terminal, the plugin stays out of the way.

## Install

In Claude Code:

```
/plugin marketplace add Toilal/cc-tty
/plugin install cc-tty@cc-tty
```

That's it: sessions started from now on are remembered (sessions already running can
still be found after a crash: *"restore my sessions"* falls back to scanning
transcripts). On Linux, the first session started in Ghostty adds the one line of
Ghostty config panes need; `/cc-tty:doctor` checks your setup. You get the latest
release (`main`); GitHub shows `develop`, where the next one is prepared.

**After installing:** run `/reload-plugins` in the session you installed from, or
start a new one; sessions you start from then on load the plugin. In Ghostty, a new
session is renamed after its repository as it starts (`api`), and once a second
session is open there, the band of your sessions shows at the right end of the line
under the prompt. On macOS, the first time cc-tty drives Ghostty (soon after a
session starts in it), macOS asks to let your terminal control Ghostty: allow it.

For the shell commands too:

```sh
uv tool install cc-tty    # or: pipx install cc-tty
```

**Requirements:** a recent Claude Code (2.1.332+, for the mod: the part of the plugin
that runs inside each session, names it, shows the band of your sessions and hands
work over), Python 3.9+ as `python3` (standard library only;
on macOS, the one that comes with the Xcode Command Line Tools is enough), and

- **Linux:** Ghostty 1.4+ (GTK) and `gdbus`; for the band's tab order, the automatic
  switches and restoring tabs in their windows and order, the accessibility bus
  (`at-spi2-core`, there on every desktop); for the automatic switches, GNOME, which
  tells how long you have been idle;
- **macOS:** Ghostty 1.3+, driven through its AppleScript support: macOS asks once to
  let your terminal control Ghostty.

Where the terminal cannot be driven (Ghostty not installed, or `gdbus` or `osascript`
missing), restore prints the commands to run instead of opening tabs; from another
terminal, it opens Ghostty windows.

Options (the band, its keys, the automatic switches, where commands run…) are set
with `/plugin configure cc-tty@cc-tty`:
[every option](https://github.com/Toilal/cc-tty/blob/main/docs/configuration.md).
Something off?
[Troubleshooting](https://github.com/Toilal/cc-tty/blob/main/docs/troubleshooting.md).

**Updating:** updates come with releases. From a shell:

```sh
claude plugin marketplace update cc-tty
claude plugin update cc-tty@cc-tty       # then restart Claude Code
uv tool upgrade cc-tty                    # or: pipx upgrade cc-tty
```

**Uninstalling:**

1. `claude plugin uninstall cc-tty@cc-tty` (or `/plugin uninstall
   cc-tty@cc-tty` in Claude Code), then `claude plugin marketplace remove
   cc-tty`.
2. `uv tool uninstall cc-tty` (or `pipx uninstall cc-tty`), if you installed
   the CLI.
3. On Linux: delete these two lines, which cc-tty added, from Ghostty's
   config (`~/.config/ghostty/config.ghostty` or `~/.config/ghostty/config`, under
   `$XDG_CONFIG_HOME` when set):

   ```
   # cc-tty: lets it open panes running a command (cc-tty split)
   config-file = ?<state directory>/ghostty-pane.conf
   ```

4. Delete the state directory: `~/.local/state/cc-tty` on Linux,
   `~/Library/Application Support/cc-tty` on macOS, `$XDG_STATE_HOME/cc-tty`
   when `XDG_STATE_HOME` is set. The `?` of the include line makes it optional:
   Ghostty ignores it once the file is gone.

### Codex CLI plugin

For local Codex CLI (tested with 0.178.0), install the plugin in Ghostty
with Python 3.9+ on PATH. It includes its own CLI, three skills and seven
tracking hooks. The Claude plugin remains independent.

```sh
codex plugin marketplace add Toilal/cc-tty
codex plugin add cc-tty@cc-tty
codex
```

If you already use the manual setup below, close your sessions and back up
`$CODEX_HOME/hooks.json` before migrating. After installation, **before
restarting Codex**, remove only the seven `cc-tty hook codex` commands from
that file. Keep unrelated handlers, even in the same group.

Review and trust the plugin hooks in Codex. On the first trusted session start,
cc-tty selects its status line in `$CODEX_HOME/config.toml` if no provider is
set. Restart Codex to pick up the change. To select it immediately or override
an existing choice, use `/statusline` → **Choose a status line provider** →
**cc-tty**. Automatic setup requires Python 3.11+ or `tomli` and skips symlinked
configuration files. Open a second tracked session and submit
a first prompt to see the [two-line band](https://github.com/Toilal/cc-tty/blob/main/docs/band.md#codex-activity).
A Codex tab, on the shared daemon or not, is a session like Claude's: the band and the
Codex footers show both under the same names and in the same order, its tab rings when
a turn ends or an approval stays pending, and `cc-tty focus`, `next` and `close` take it
by name. After a crash, `cc-tty restore` reopens the Codex tabs with Claude's,
[each as it was started](https://github.com/Toilal/cc-tty/blob/main/docs/cli.md#codex-tabs).
To walk the sessions with keys from Codex,
install the shell CLI and launch [`cc-tty codex --keys`](https://github.com/Toilal/cc-tty/blob/main/docs/cli.md#codex)
in each Ghostty tab.
Try `$cc-tty:sessions` to list the sessions of both agents, focus or close one, or visit
the next waiting tab, `$cc-tty:tab` for a new Codex or Claude tab and `$cc-tty:doctor` to check the setup.

To update, run `codex plugin marketplace upgrade cc-tty` and reinstall with
`codex plugin remove cc-tty@cc-tty` then `codex plugin add cc-tty@cc-tty`.
Restart Codex and review changed hooks. To disable, choose **Default status
line** in `/statusline` and disable cc-tty in `/plugins`. To uninstall,
run `codex plugin remove cc-tty@cc-tty` then `codex plugin marketplace remove cc-tty`.
Your session history, cc-tty state and other plugins are preserved.

### Optional Codex CLI tracking

For older clients or a manual setup, use the following instead of the plugin.

Install the shell CLI above and make sure `cc-tty` is on your PATH. For local
Codex CLI (tested with 0.172.0), merge these entries into
`$CODEX_HOME/hooks.json` (normally `~/.codex/hooks.json`). Keep any hooks you
already use.

```json
{
  "hooks": {
    "SessionStart": [{"hooks": [{"type": "command", "command": "cc-tty hook codex"}]}],
    "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "cc-tty hook codex"}]}],
    "PermissionRequest": [{"hooks": [{"type": "command", "command": "cc-tty hook codex"}]}],
    "PostToolUse": [{"hooks": [{"type": "command", "command": "cc-tty hook codex"}]}],
    "Stop": [{"hooks": [{"type": "command", "command": "cc-tty hook codex"}]}],
    "Interrupt": [{"hooks": [{"type": "command", "command": "cc-tty hook codex"}]}],
    "SessionEnd": [{"hooks": [{"type": "command", "command": "cc-tty hook codex"}]}]
  }
}
```

In Ghostty run `codex --no-daemon` (or `codex --no-daemon resume`) and review
and trust these commands when Codex asks. On the shared daemon, cc-tty follows the
activity of the tabs whose conversation it knows. It lists and names every Codex tab
either way: from another tab try
`cc-tty ps`, then `cc-tty focus api` for a repository named `api`.
On macOS, use Ghostty 1.4+ to identify a Codex tab by its terminal device.
When Codex is running on Ghostty 1.3 for macOS, closing a Claude session
stops just its process because a title alone cannot identify its tab safely.
`cc-tty doctor` checks all seven registrations in the user file and installed plugin. Use unfiltered hooks
or exact event names. The check cannot verify arbitrary Rust regular expressions,
other configuration sources or trust decisions.

If two local processes resume the same conversation, its ID selects the
most recently attached live process. When that process exits, the other
one remains selectable.

cc-tty stores the thread ID, working directory, Codex home, transcript path,
process and terminal identifiers, turn ID and activity in its local state.
The [activity hooks](https://github.com/Toilal/cc-tty/blob/main/docs/band.md#codex-activity) only observe events and
never give an approval decision.
It discards the rest of the event. The same record, with the tab's name, is kept of
every Codex tab it finds, hooks or not, for `restore`. To turn tracking off, close the sessions
and remove only the cc-tty entries. Existing records stay on disk.

## Features

### 🪟 Tabs, panes and dev servers from one prompt

> *"Open each project in its own tab, with its dev server in a pane on the right."*

Claude writes the plan, cc-tty carries it out one tab at a time, in the window of
the session that asked: the tab, then its panes, then the next tab, and brings you
back to the tab you asked from. Every tab and pane it opens is remembered: a crash
takes none of them away, dev servers included.

And when Claude is about to start something that keeps running, that you will want to
watch, or that needs you (a dev server, `tail -f`, a login, an interactive tool), it
asks first, in Claude Code's own question dialog:

> Where should `npm run dev` run?
> **Run it here** · **Pane on the right** · **Pane below** · **New tab**

The first answer is what Claude Code does without the plugin. Tired of the question?
The `run_commands` plugin option picks for you: `here`, `pane-right`, `pane-down`,
`pane-left`, `pane-up` or `tab` (`ask` by default); `run_commands_also` and
`run_commands_never` add commands to those it knows or take some away (`just serve`,
`ssh`). Say where in your request ("start the server on the right") and that wins over
both. Where a command goes is the plugin's
question, whether it runs stays Claude Code's: a command it would ask about with Bash
is asked about first, one it would refuse never starts. Stop a dev server (Ctrl-C) and its
pane stays, a shell with the command in its history: Up brings it back, to run it
again (bash and zsh). The tab keeps its name, `■ dev server` at the prompt, `▶ dev
server` once the command runs again.

### 🧭 One repository, one session

Ask Claude for work in another repository and cc-tty steps in before anything is
touched, asking where the task should go.

> This is work on **api**, outside **web**, with this task: … Where should it be done?
> **Keep working here** · **Keep working here, for every repository** · **Send to an open tab** · **Open a new tab**

Say it beforehand and nothing is asked: tell Claude to do everything in this tab, or to work on its
own, in the conversation or in `CLAUDE.md`, and the work on every repository stays in the session.

Send the task to the Claude or Codex tab already open on that repository and it comes to the
front (the one already working on a task with this session offered first), or start a fresh Claude session in a new tab, named after its repository (`api`): Claude keeps
the session that sent it posted, at each important step and once done. Keep working here and it stops asking about
that repository until an hour goes by without this session touching it, or about any repository for the
whole session if you choose so. Your sessions stay focused, and so do their contexts.

A new tab runs Claude or Codex, as you choose: Codex CLI starts in the displayed directory with the task.
An open Codex tab with no turn at work gets the task as its next turn. Follow its
progress there: Codex does not report back to Claude.

Codex sessions ask too. One about to change another repository stops and asks you the
same question in its own words, unless its conversation or `AGENTS.md` already says
where the work goes; your answer, as a message, settles it.

The `hand_over` plugin option asks only in a supported terminal (`terminal`) or never
(`here`). With `parent_in_name` on, a new Claude tab on another repository is named after
the session that sent the task, then the repository (`web > api`).

Every new session is named after its repository as it starts (`api`, then `api2`…), so the band, tabs, `/resume`
and `cc-tty ps` tell them apart at a glance. Resumed
and restored sessions keep their own name; the `auto_name` option turns it off.

### ⏭️ Walk your sessions

As soon as a second Claude session is open in the terminal, a band at the right end of the
line under the prompt, where Claude Code shows its modes, lists them all, in the order
of the terminal's tabs; walking the band is going from session to session with its keys:

<img src="https://raw.githubusercontent.com/Toilal/cc-tty/develop/docs/media/band.svg" alt="The band under the prompt: the sessions before and after this one, 3 sessions working, a question from api, a dot per session" width="560">

Each dot is a session, the disc yours: orange asks you something, red is at work, a
dotted green ring finished its turn. The questions waiting show in orange, and how
many sessions are at work (`3 sessions working`; a single one when it is not yours).

Typed at the prompt, even with a draft in it:

| Keys | Take you to |
|---|---|
| Ctrl+← Ctrl+→ | the session before or after, round the list |
| Ctrl+↑ | the questions waiting: answer them all, one after the other, then back where you were |
| Ctrl+↓ | the next session at work, to keep an eye on your agents |

Hold a key to run along the list: the tab comes to the front once you let go. Plugin
options pick other keys (`keyboard`: Shift or Alt with the arrows, or the numeric
keypad), another order (`order`: the sessions waiting for you first, or by start), or
a band of its own above the prompt, with buttons to click (`band`). Every key and
option, and the keys Ghostty or GNOME may keep for themselves:
[the band](https://github.com/Toilal/cc-tty/blob/main/docs/band.md).

### 🔔 Know which one needs you

A session that finishes its turn, asks you a question or needs a permission rings its
tab: in Ghostty, a 🔔 shows in the tab's title until you visit it, and the window asks
for attention. No sound unless you turned Ghostty's bell audio on. The `notify` plugin
option chooses what rings: `all` (the default), `questions` (only questions and
permissions, not finished turns) or `off`.

### 🤖 Taken to them once you are idle

Turn on `auto_switch` (`all`, or `questions` for questions and permissions only) and,
once you stop typing for a few seconds, the band counts down to the next session
waiting for you, then the watcher (cc-tty's one background process, which follows
your sessions in the terminal) takes you there; once none is left, back where you were. Any
key calls it off, a draft in the prompt keeps you where you are, and it never leaves
a session that asks you something. Walking the band yourself pauses the switches
for 10 minutes after your last step, then they resume by themselves. Not now? `cc-tty waiting pause 1h`. It needs
GNOME on Linux (or macOS) to tell that you are idle; the details are in
[the band](https://github.com/Toilal/cc-tty/blob/main/docs/band.md#taken-to-them-once-you-are-idle).

### 🔁 Pick up where you left off: after a crash, the next morning, on Monday

One command reopens every session you had open **in its window, in its tab's place**,
resumed where it stopped: same conversation, same directory, same Claude account.

- **After a crash or a reboot:** everything the terminal took down with it, back in seconds.
- **The next morning, or after the weekend:** quit the terminal or shut the laptop down in
  the evening, and the next day the same command brings back yesterday's tabs, telling
  you where each session stopped (your last prompt, Claude's last answer) so you know
  what was next.

Sessions you closed on purpose stay closed, closing a tab or a window included, and
sessions still running elsewhere are left alone. Closed one by mistake? `--closed`
reopens the last tab or window you closed, or the last session you left with `/exit`.

> *"My PC crashed, bring back everything I had open."*
>
> *"Good morning! Reopen yesterday's sessions."*
>
> *"Back from the weekend: where was I?"*

### 🗂️ All your sessions, one command away

```sh
cc-tty ps                 # every running session: name, account, state, repository
cc-tty focus api          # jump to its tab
cc-tty next               # jump to the session waiting for you
cc-tty waiting pause 1h   # no automatic switch for an hour
cc-tty close api2         # close its tab for good
cc-tty split right ~/api  # a new session in a pane on the right
cc-tty split down --run "npm run dev"   # or any command: a dev server, logs…
```

Or just ask Claude: *"open `<project>` in a new tab"*, *"run the app in a pane on the
right"*, *"run the tests below"*, *"go to the api tab"*, *"close the dev server"*. The
plugin's skills know the commands, so Claude never has to read their help.

### 👥 Multi-account aware

Work and personal Claude accounts side by side (several `CLAUDE_CONFIG_DIR`)? Each
session is restored, listed and opened under its own account. A new Claude tab starts
on the account a new terminal in its directory would pick (claude-switch, direnv, a
shell hook) or, with the `same_account` plugin option, on the account of the session
opening it.

## What it runs, reads and stores

cc-tty makes no network request of its own. The Claude or Codex session you choose handles the task as a prompt and may send it to its configured provider. With `classify_answers` on (the default), it asks Claude Code for one small model call (haiku) as each turn ends: the end of that turn's answer goes, through the session's own Claude Code client and account, to the model provider that wrote it, nowhere else. Before it asks where work on another repository goes (`hand_over`), it has the session's own model read the conversation, by the same way, to tell whether you already said it. Every hook, tool, process, file and signal it uses is listed in
[the plugin's README](https://github.com/Toilal/cc-tty/blob/main/plugin/README.md#what-it-runs-reads-and-stores):
what the hooks and the mod do, what the watcher reads, what it stores and for how
long, the programs it runs and what it changes.

Found a security problem? Report it privately, as the
[security policy](https://github.com/Toilal/cc-tty/blob/main/SECURITY.md) says.

## Learn more

- [Website](https://toilal.github.io/cc-tty/): the demo video and the features at a glance
- [The band](https://github.com/Toilal/cc-tty/blob/main/docs/band.md): every key
  and option, the automatic switches
- [Command line reference](https://github.com/Toilal/cc-tty/blob/main/docs/cli.md)
- [Configuration](https://github.com/Toilal/cc-tty/blob/main/docs/configuration.md):
  every plugin option and environment variable, the state directory
- [Troubleshooting](https://github.com/Toilal/cc-tty/blob/main/docs/troubleshooting.md):
  symptoms, causes and fixes
- [How it works](https://github.com/Toilal/cc-tty/blob/main/docs/how-it-works.md):
  what counts as interrupted, the hand-over, driving the terminal (Ghostty on Linux and macOS)
- [Development](https://github.com/Toilal/cc-tty/blob/main/docs/development.md):
  setup, running your working copy as the plugin, releases
- [Privacy](https://toilal.github.io/cc-tty/docs/privacy.html): no data collected,
  what stays on your machine and for how long
- [Changelog](https://github.com/Toilal/cc-tty/blob/main/CHANGELOG.md)

> **Status:** early. Daily-driven on Linux; macOS support is new: issues and ideas are
> welcome.

## License

MIT
