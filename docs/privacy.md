# Privacy

cc-tty (the `cc-tty` plugin for Claude Code, and the `cc-tty` command) collects
no telemetry and makes no network request of its own. When you hand over a task,
the receiving agent can send it to its configured model provider.

With the `classify_answers` option on (the
default), as each turn ends, cc-tty asks Claude Code
for one small model call (haiku) on the end of that turn's answer, to tell whether it
leaves something to you. That text goes through the session's own Claude Code client
and account to the model provider that wrote it, nowhere else, and is billed there as
a few tokens.

Before cc-tty asks where work on another repository goes (the `hand_over` option), it has
the session's own model read the conversation, to tell whether you already said it. The
conversation goes where the session's requests go, through the same client and account,
nowhere else, and is billed there as one more short request. In a Codex session, your
messages and `AGENTS.md` instructions in that conversation go to one ephemeral `codex
exec` request, on your Codex account, which keeps no conversation. With `hand_over` set
to `here`, nothing is asked and nothing is read.

The [plugin's README](https://github.com/Toilal/cc-tty/blob/main/plugin/README.md#what-it-runs-reads-and-stores)
lists, in technical detail, everything it runs, reads and stores.

## What it reads, on your machine

- **Claude Code's files:** the list of live sessions, the account email of each
  Claude config directory (to tell your accounts apart), and the transcripts of the
  sessions it lists or restores: their titles, and their last prompt and reply, to
  show where each one stopped. When you ask Claude to list your interrupted sessions,
  it is shown a short excerpt of each one's last prompt and reply, for the sessions
  of its own Claude account only: of your other accounts' sessions, it sees when
  they were last active, not what they said.
- **Your processes:** which Claude sessions run, and in which terminal tab
  (`GHOSTTY_SURFACE_ID` and a few other variables of their environment).
- **Your terminal (Ghostty):** the titles of its windows and tabs, and which one has the focus.
- **Your activity:** how long you have been idle, only while the automatic switches
  are on (or a switch is announced, or a question answered); whether the prompt box
  holds a draft, never what the draft says.
- **Your last prompt**, kept in memory only, to hand it over to the Claude session
  you pick.

## What it stores, and for how long

Everything it stores stays in its state directory (`~/.local/state/cc-tty/` on
Linux, `~/Library/Application Support/cc-tty/` on macOS,
`$XDG_STATE_HOME/cc-tty/` when that is set), readable by you only:

- a record of each Claude session (its id, directory, Claude config directory,
  terminal tab, how it ended, the plugin's options and version), deleted 14 days after
  the session ended;
- a record of each Codex tab, to reopen it after a crash (its name, directory,
  `CODEX_HOME`, conversation id and the path of its file, its process and terminal, how
  it ran and ended), kept as long;
- a record of each tab cc-tty opens, deleted 14 days after the tab closed. It
  contains the command and any first prompt until Claude takes it or the launcher
  reads it to start Codex. If the launcher never starts, the prompt can remain
  until cleanup. Other local users may see prompts in process arguments with `ps`.
- snapshots of the terminal's windows and tab titles, to reopen tabs in their places: the
  last 50 are kept;
- the activity of Codex conversations, for the band and the bell: thread and turn IDs,
  the state of the turn, its dates, and the process that runs them, never what they
  say ([details](band.md#codex-activity));
- the plugin's `notify`, `auto_switch` and `auto_switch_delay` options as last used;
- the log of the automatic switches (its last 200 entries) and a note of any of its
  files it could not read.

## What it shares

A task you hand over to another Claude session goes to that
session, on this machine, through Claude Code's own local delivery; a task handed to
a new Claude or Codex tab is that tab's first prompt. A task handed to an open Codex
tab goes to Codex's daemon, over its local socket, as the next turn of the
conversation the tab shows.

## Deleting it all

Uninstall the plugin (`/plugin uninstall cc-tty@cc-tty`) and delete the state
directory: nothing else is left behind, except the one `config-file` line
cc-tty adds to Ghostty's configuration on Linux, at the first session started in
Ghostty, which the README's
[uninstall steps](https://github.com/Toilal/cc-tty/blob/main/README.md#install)
tell how to remove.

## Contact

Questions go to the [issues](https://github.com/Toilal/cc-tty/issues); a security
problem is reported privately, as the
[security policy](https://github.com/Toilal/cc-tty/blob/main/SECURITY.md) says.

## Codex footer

Selecting cc-tty in Codex sends a snapshot of the displayed thread to the
bundled local Python process over MCP standard I/O. It can include account and
usage data. The provider uses the thread ID and configured display fields,
reads the local watcher roster and pending switch, starts the watcher when none
runs, and queries terminal size.
It saves and logs no snapshots, sends no network or model requests and never
responds to approval prompts. Choose the default status line to stop these reads.
