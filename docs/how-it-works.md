# How cc-tty works

cc-tty is made of four parts, named the same way throughout these pages:

- **the hooks**: Claude Code's `SessionStart`, `Stop` and `SessionEnd` run
  `cc-tty hook …`, which records each session and how it ended;
- **the mod**: the plugin's code that Claude Code runs inside each session
  (`hooks/register.ts` and the modules it imports). It names the session, asks
  before work goes to another repository, records whether the session works or
  waits, and draws the band;
- **the watcher**: one background process per machine, `cc-tty watch`, which
  lists the sessions in the terminal for the band and makes the automatic switches;
- **the launcher**: `cc-tty exec-run`, run by every tab or pane cc-tty
  opens, which records what runs there and how it ended.

The **band** is the list of your sessions that each session shows by its prompt;
**walking** it is going from session to session with its keys; a **switch** is the
watcher bringing a waiting session's tab to the front by itself; the **hand-over**
is sending a task to Claude or Codex on the repository it is about.

## Remembering sessions

- A `SessionStart` hook records each interactive session (id, cwd, `CLAUDE_CONFIG_DIR`,
  Claude's pid, Ghostty surface) under the [state directory](configuration.md#state-directory)
  (`~/.local/state/cc-tty/` on Linux, the path used below); the `Stop` hook
  records a session the plugin was loaded into after it started. A `SessionEnd` hook
  records how it ended. Non-interactive runs (`claude -p`, the SDK) are ignored.
- A session is **interrupted** when its process is gone without a deliberate exit
  (`/exit`, `/clear`, `/resume` to another conversation, logout, `cc-tty close`):
  ended by a signal, or with no end recorded at all. Killed processes (SIGHUP, SIGTERM,
  SIGKILL) count as interrupted.
- A crash and a closed tab look alike (Ghostty sends SIGHUP either way), but only a
  crash takes Ghostty down. Each record keeps the Ghostty process it ran under (pid and
  start time). When that Ghostty still runs 10 seconds after a session or tab ended by
  a signal, the user closed its tab or window: it is recorded as **closed**. A
  detached process started by the ending tab checks it, so that a tab closed just
  before quitting Ghostty is not reopened the next day; the hooks (in the background,
  at most once a minute across sessions), `list` and `restore` check it again. Quitting Ghostty, a reboot or a kill take Ghostty down
  too, so their sessions stay interrupted. `--closed` brings back the closed ones
  instead: the last tab or window closed (closed within two minutes of each other),
  or every one with `--all`. It counts as closed a session left with `/exit`, Ctrl+D
  or a logout too (a closed tab can end it that way), never one that went on with
  another conversation in its tab (`/clear`, `/resume`).
- By default, only the **last batch** is restored: the sessions interrupted within two
  minutes of the most recent one, i.e. what a single crash took down.
- A power loss, a freeze or SIGKILL records no end. Such sessions and tabs are dated
  once, when first found gone (by the hooks, `list` and `restore`), together with
  the others found gone with them, however long each had been idle:
  - when the Ghostty they ran under went, if it recorded the end of others;
  - else at the boot, for those last alive before it;
  - else when the last of them was last alive.

  The first time cc-tty looks, nothing tells since when a session is gone: each
  is dated when it was last alive. Records are deleted 14 days after their end,
  never before they have one.
- A Codex tab is recorded each time cc-tty looks at the running sessions, with no hook:
  its name, directory, `CODEX_HOME`, conversation, tab, process and terminal, and
  whether it runs on Codex's shared daemon. The watcher looks every 5 seconds; without
  it, the hooks of Claude and Codex do in the background, as do `ps`, `list` and
  `restore`. Nothing tells the end of a client of the daemon: gone while its Ghostty
  still runs 10 seconds later, it was closed; gone with it, it was interrupted, even
  when the daemon goes on with its turn. A tab whose conversation is not known is
  recorded too, so that `restore` can name it.
- Sessions still running somewhere are skipped, using Claude Code's own registry of live
  sessions (`<config dir>/sessions/*.json`). So is a tab cc-tty opened whose
  session went on elsewhere since (resumed by hand): that session is restored only if
  it was interrupted again, at that date.
- One `restore` runs at a time, and what it reopens is not restored again while its
  tabs start (a minute at most).
- Each session reopens in its directory, under its Claude account (`CLAUDE_CONFIG_DIR`).
- Each tab reopens once. A tab cc-tty opened (see below) restarts what it ran,
  and the session that ran inside it is not reopened beside it. A tab whose
  conversation Claude Code moved to a background job resumes that job's
  conversation, not the one it was left showing; the job gets no tab of its own.
  cc-tty notes which tab each moved conversation belongs to while both run,
  since a crash leaves no trace of it in Claude Code's files, and drops the note at
  the tab's next turn once Claude Code names no job for it.

### Tabs cc-tty opens

Every tab or pane cc-tty opens (`open-tab`, `split`, `restore`, the hand-over)
runs the launcher, `cc-tty exec-run <id>`, with a record under
`~/.local/state/cc-tty/runs/`. The record holds the tab's command and, for a new
Claude session, its first prompt (`--prompt`, or the task handed over), dropped once
the session has taken it: once its transcript holds a prompt or a reply. The
launcher:

- records its process and titles the tab `▶ <name>`, then runs the command through
  your login shell: a new or resumed Claude session, or yours (`--run`);
- for Claude, follows which session runs in the tab (its id changes on `/clear`),
  so `restore` resumes that conversation, even on an account whose Claude Code does
  not run cc-tty's hooks;
- once the command ends, Ctrl-C and `/exit` included, records the end as
  deliberate: a Claude tab closes when Claude is quit, while a command's tab (or a
  Claude one that failed) becomes a plain shell, so its last output can be read; a
  command's shell has the command in its history (bash through an `--rcfile`, zsh
  through a relaying `ZDOTDIR`, each loading the user's own rc files first), so Up
  brings it back to run it again, and keeps the tab's name over the title the
  user's prompt would set: `■ <name>` at the prompt, `▶ <name>` while the command
  runs again, `▶` and the first three words of another command while it runs (bash
  through a `DEBUG` trap, left out when the user has one of their own, or
  bash-preexec's `preexec_functions`; zsh through `precmd` and `preexec` hooks moved
  last at each run; fish through `fish_title` and its `fish_preexec` and
  `fish_postexec` events, run with `-C` after its config); a
  signal while it runs (Ghostty sends SIGHUP when it closes or crashes) records it as
  interrupted, hence restorable, unless Ghostty outlives it (a closed tab, see above).

A Claude tab whose session never took its first prompt reopens with its command and
prompt. `ps` lists the command tabs beside the sessions, `focus` and `close` find
them by name, and layout snapshots place them by their `▶ <name>` title.

### Windows and tab order

The watcher snapshots the layout each time it reads Ghostty's tabs: when the sessions
or the focused terminal change, else once a minute. When it does not run, the hooks
do, in the background: when a session starts (at most every 3 seconds) and when
Claude finishes a turn (at most every 20 seconds). A snapshot lists, per Ghostty
window, the sessions of its tabs in order (panes of one tab in a row), read from Ghostty
(AppleScript on macOS, the accessibility tree on Linux). Tabs are matched to sessions
by title: Claude Code shows the session's name, else its conversation title. Codex shows
what `tui.terminal_title` lists, by default the conversation's name and its project's:
a tab whose title leaves its name out is found by its project's. When both agents show
the same words, the sign in front tells them apart: Claude Code always has one, an idle
Codex has none and a working one a braille spinner (`⠹`). A title two tabs may
show is left out, never given to either. The last 50 distinct snapshots are kept under `~/.local/state/cc-tty/layouts/`.

`restore` follows the snapshot holding most of the sessions to restore (a session
opened after the crash may have taken a newer one): one new window per window they
were in, tabs in their order. Sessions no snapshot knows go last. When the window
`restore` runs from holds only the tab running it (the window opened after a reboot
to ask Claude for the restore), that window takes the first window's tabs instead of
staying empty beside a new one; the others still get new windows. `--target` forces
either way. Where that window's tabs cannot be counted (outside Ghostty, no
accessibility tree on Linux, a tab cc-tty cannot tell by its title), new windows
it is. `cc-tty snapshot --show` prints the last snapshot.

### Sessions started before the plugin was installed

Hooks only know about sessions started after installation. `--scan` finds candidates in
the transcripts Claude Code wrote recently instead: a killed session leaves its
transcript written at the instant it died.

```sh
cc-tty list --scan --since 1 --config-dir ~/.claude-work
```

`--config-dir` (or `CC_TTY_CONFIG_DIRS`, colon-separated) adds config dirs besides
`~/.claude`, for setups with several `CLAUDE_CONFIG_DIR`. The current
`CLAUDE_CONFIG_DIR` and claude-switch
accounts (`~/.claude-switch/accounts/*`) are found on their own.

## Naming sessions

When you start a new interactive session yourself, in a tab you opened, the mod names
it after its repository (else its directory), numbered when another running session has the name: `api`, `api2`… (the
same rule as `open-tab`). It works the name out while the session starts and queues
`/rename` right away, which Claude Code applies as soon as the session is ready; until
then the tab shows Claude Code's default name (`<directory>-<hex>`), which is replaced.
A name of your own (`claude --name`, `/rename`) is kept, and so is a resumed
session's, named or not: the mod names only a session Claude Code started afresh
(`SessionStart`'s `source` is `startup`), never one resumed or forked (`claude
--resume`, `--continue`, `restore`), and reads none of its conversation to tell. Sessions in the Claude tabs
cc-tty opens are named when it opens them (`claude --name`), or resumed: the
launcher sets `CC_TTY_RUN_ID` for their command, and the mod leaves them alone too.
A `claude` started in a command tab cc-tty opened (`run_in_terminal`, `--run`) takes
the tab's name when the tab was given one (`autopilot #2435`), numbered when taken,
else its repository's. Claude Code applies a `/rename` once the session is idle, so a
session started with a prompt keeps its default name until its first turn ends: when
`run_in_terminal` names the tab or pane and its command is one plain `claude` that
names, resumes, continues or attaches to none, the mod adds `--name` to the command
instead, and the session starts named. An organization's plugin can keep `SessionStart` from the mod:
it then names the session as it starts, and the `SessionStart` command hook's record
tells a resumed one.
The `auto_name` plugin option turns it off (no `auto-name` process, no `/rename`), and
so does `CC_TTY_AUTO_NAME=0` in the environment.

### One list of names

Claude Code and Codex tabs take their names from one list: with one of each open on
`api`, one is `api` and the other `api2`, whichever came first and however they were
started. A name counts as taken by a running session of either agent, by a tab being
opened, and by a session about to take it; names are given one at a time, under a
lock. A name is free again once its session ends, and a running session is never
renumbered.

A Codex tab is found from its process: an interactive `codex` of yours whose
environment names a Ghostty tab, on Codex's shared daemon or with `--no-daemon`.
`codex exec` and the app server are not listed. No hook and no first prompt is
needed. Several found at once are named in the order they started. The name stays
with the process, in `names.json` in the state directory.

The tab's conversation is known from the [hooks](../README.md#optional-codex-cli-tracking),
from `codex resume <id>`, or from the daemon, which cc-tty asks which conversations
it runs. The daemon does not say which tab shows which one: cc-tty ties them only
when a single conversation was started in the directory since the tab opened, and no
other tab there was unidentified at the same time. It never guesses. After a `/new` or a `/resume` in a tab that neither the
hooks nor [`cc-tty codex`](cli.md#codex) follow, the tab keeps its name.

When Codex's title shows the conversation's name (`thread-name` in
`tui.terminal_title`, as by default), a conversation of the daemon that has no name
gets its tab's, which the title then shows. With a title that leaves the name out,
the conversation is not renamed: Codex titles it by itself after the first prompt,
and that title is not taken for a name of yours. A name you gave a conversation
(`/rename` in Codex) or resumed it under is kept, and counts as taken. A resumed
conversation still named as cc-tty names tabs (`api`, `api2`) keeps that name when no
other tab has it, and takes the next free number otherwise.

Codex records your `/rename` and its own title alike. The first name of a conversation
that had none is therefore read as Codex's title: with `--no-daemon`, or a title that
leaves the name out, the tab keeps the name cc-tty gave it, and that first name only
counts as taken. A second `/rename`, or resuming the conversation, makes that name the
tab's.

## Sessions waiting for you

A session runs **in a supported terminal** when its terminal's backend says so: for
Ghostty, when its `TERM_PROGRAM` is `ghostty`, or, with no `TERM_PROGRAM`, when it has a
`GHOSTTY_SURFACE_ID`: an editor's terminal or a multiplexer started from a Ghostty tab
inherits the surface but names itself, and the tab is not its own. The band, the bell,
the switches, `run_in_terminal` and the `hand_over` option's `terminal` follow this
rule.

Each Claude session's last state is a small file, `attention/<session id>.json` in the state
directory: `working`, `waiting` or `done`, since when, the session's `auto_switch` and
`auto_switch_delay` options, and whether the user visited it since (`served`).

The mod follows Claude Code's own `session.state`: `busy` is `working`, `waiting` (a
permission prompt, a question, a dialog) is `waiting`, and `idle` after either is
`done`, the turn over. It records each change with `cc-tty signal`. `SessionEnd`
deletes the file. Sessions without one (started before the plugin was loaded) show
`-` in `ps`.

Claude Code tells no finished turn from one that leaves something to the user: both
are `idle`, a question asked in prose included. With `classify_answers` on, as a
turn ends (once the session has stayed `done` for `classify_answers_delay` seconds,
0 by default), the mod has a small model (`$.model.complete`, haiku, on the session's account) read the end of
the turn's answer (`turn.complete`): `you` (a question, a decision, a step for the
user to take), `continues` (it waits for work already running, which will wake it)
or `done`. On `you`, still idle, the session is recorded `waiting`: the band shows it
orange and its question key reaches it, and its tab rings as `notify` says for
questions, unless its terminal has the keyboard: the user is before it. With a
delay, a turn the user answers before it, or that background work picks up again,
is never read; a refused or failed call leaves it `done`.

On `waiting` and `done` (as the `notify` option says), cc-tty rings the session's
bell: it writes BEL (`\a`) to the terminal Claude draws in, found from Claude's pid
(`/proc/<pid>/fd/0` on Linux, `ps -o tty=` on macOS), only when the session runs in
Ghostty. Ghostty's `bell-features` do the rest: `title` (a 🔔 in the tab's title until
the tab is focused) and `attention` (the window's urgency hint, the dock icon bouncing
on macOS) are on by default, `audio` and `system` off.

A **Codex tab** has its state from [Codex's hooks](band.md#codex-activity), in a file of its
own (`attention/codex/`). On a server of its own (`--no-daemon`, `-c`, `--profile`), the hooks run in the tab. On the shared
daemon they know a conversation, not a tab: their state is that of the tab showing it,
and a tab whose conversation is [not known](#one-list-of-names) has no known state. What
a conversation did before its tab opened waits for no visit. Codex has no mod: the
watcher rings its tabs, as `notify` says, and only once an approval has been pending
for 2 seconds, since Codex asks its hooks before it knows whether the approval needs
you. No hook tells that an approval was settled before its command ends: the watcher
asks the shared daemon whether the conversation still waits for you, and rings when it
cannot tell. `notify`, `auto_switch` and `auto_switch_delay` are those the mods last gave
(`waiting/options.json`), their defaults as long as none did. `cc-tty waiting start
--session codex_UUID --auto-switch all` sets them for one Codex session alone.

The **queue** is the sessions in Ghostty that are `waiting` or `done` and that the
user has not visited since: `waiting` first, then `done`, each the longest waiting
first. `cc-tty next` goes to the first of it, its own session left out, and marks
it visited: the next call goes to the one after.

### The watcher

The watcher, `cc-tty watch`, runs while sessions are open in Ghostty, one per
machine whatever the account (a lock file, `waiting/watch.lock`). A session starts
it, unless one runs, when it starts in Ghostty (`waiting start`, which also sets the
session's `auto_switch` and delay, as its mod has them, in the record of its state)
and at each change of state. A Codex starts it too, from its hooks (a tool's end
aside), or from its footer every 10 seconds at most while none runs. It stops once no session runs in Ghostty, and restarts
itself when cc-tty's code changes on disk.

It records its version and the folder it runs from in `waiting/watcher.json`. A
plugin update installs each version in a folder of its own: a session of a later
version, or of the same version once that folder is gone, asks the watcher to step
down (`waiting/step-down.json`, read every second) and starts its own, which waits up
to 10 seconds for the lock. Asked by an earlier version, the watcher stays. A watcher
of 0.8.0 or before, which records nothing, is ended instead. `cc-tty doctor`
shows the running watcher's version.

Every second, the watcher reads:

- how long the user has touched neither keyboard nor mouse, only while a session's
  `auto_switch` is on, a switch is announced or a question is being answered.
  On Linux it asks GNOME's `org.gnome.Mutter.IdleMonitor` (Wayland and X11) four
  times a second, over one D-Bus connection kept open (`dbus.py`, on the bus of
  `DBUS_SESSION_BUS_ADDRESS`, else `$XDG_RUNTIME_DIR/bus`). On macOS it reads
  `HIDIdleTime` from `ioreg`, a process each time, once a second. Without either, it
  never switches, and asks again a minute later.
- which terminal has the keyboard: the focused Ghostty window's title, which Ghostty
  takes from its focused tab's focused pane, matched to a session's name, both
  without the glyphs in front. A session without a name is never switched from. On
  Linux, the accessibility tree tells which window is active (see
  [below](#linux)). On macOS, AppleScript's `front window`, when Ghostty is
  frontmost, costs an `osascript`: it is read every second while a session waits or
  a switch is under way, every 5 seconds otherwise. No title, another application,
  or a title no Claude session has (a shell, a dev server): no switch.

The idle time does not tell a key from the mouse. So the mod of each session with
`auto_switch` on notes every key pressed there (`ui.key`, in `waiting/keyboard`, at
most twice a second). A key always ends an idle spell. Other input ends it only when
seen again within a second (two samples in a row on macOS): a mouse moved or a
scroll does, a mouse nudged does not.

The session with the keyboard counts as visited.

A tick that fails (Ghostty or a bus not answering as expected, a state file that
cannot be written) does not stop the watcher. It calls off the switch it announced,
logs one `tick failed` line while the same failure repeats, writes the traceback to
`waiting/watch-error.log` and tries again 1, 2, 4… up to 30 seconds later. After ten
failures in a row it gives up (`watcher gave up`); the next session that changes
state starts another.

### The band

The watcher lists every session in Ghostty, of either agent, for the bands of the
Claude tabs and the footers of the Codex ones (`waiting/sessions.json`), under its name
alone, each with its state and whether it is in the queue, in the `order` the mods pass it
(`waiting/order`):

- `tabs` (the default): as Ghostty's tabs, window by window, read from the
  accessibility tree (or AppleScript) and matched to the sessions by title: by name,
  else, for a session without one, by its conversation's title, read from its
  transcript as it grows. Walking every tab is costly: the watcher reads them again
  when the sessions or the focused terminal change, else once a minute.
- A tab's title is its focused pane's, so a session in another pane of it shows in
  no title. The watcher learns its tab when the user moves between the panes, one
  session leaving the titles as another one comes in (`waiting/tabs.json`), and lists
  the panes of a tab by start. Sessions of no known tab come last.
- `waiting`: `waiting` first, then `done`, each the longest waiting first, then those
  in no known state, then those at work.
- `oldest`, `newest`: by Claude Code's `startedAt`.

A session changing state writes it into the list at once (`signal`), ahead of the
watcher's next look. The mod of each session reads the list every second (every
3 seconds while its session is the only one), and every half second while a switch
is announced or the band is being walked.

The band shows while another session is open in Ghostty, or a switch is announced.
Its parts, the same in both places it can be drawn:

- a dot per session in its state's color: a heavy `⭘` in orange asks a question, a
  dotted `◌` in `success` green finished its turn, a heavy `⭘` in `error` red is at
  work, a grey `○` has no known state; the full `●` is the session shown. Past 20
  sessions, the dots give way to a count (`3/25`);
- the session shown, between the sessions before and after it in the list, each
  with the key that goes there;
- the questions of the other sessions, in orange, the oldest first, three named at
  most: `? api, web, docs +2 (Ctrl ↑)`;
- the sessions at work, in red, the session shown included, a session asking a
  question counting as at work: `3 sessions working (Ctrl ↓)`. A single one shows
  only when it is not the session shown: `1 session working`;
- the countdown of an announced switch, beside the session it goes to.

With `band` at `hint` (the default), the terminal draws no line of its own: the band,
as text, sits at the right end of the line under the prompt, before Claude Code's
mode labels (`SessionMode`), its dots, questions and sessions at work on the row
below. Both rows keep to the width Claude Code's footer leaves them: the pause is
said in fewer words first, then the neighbours' names are cut, then left out, and the
questions' names give way to their count (`? 2`).

With `band` at `above`, every
session draws the band on a line of its own above the prompt (`AbovePrompt`), with
buttons to click: ◀ and ▶ go to the session before or after, round the list. With
`switches`, the band shows above the prompt only while a switch is announced, and in
the session a switch brought you to for 30 seconds, until a key is pressed. A survey
of Claude Code's own takes the band's place.

### Walking the band

The keys walk the list in place, round it: the session before or after, the first or
the last, the next question (the oldest first, round them), the next session at work
(round them), and, with the keypad, `5` resumes the switches. The `keyboard` option
picks the keys: the arrows with Ctrl (the default), Shift or Alt, or the keypad's
`4`, `6`, `7`, `9`, `0`, `1` and `5`, alone or with a modifier. Every key:
[the band](band.md#keys).

Each key moves the session the band shows (the pick), and that session's tab comes
to the front once the keys rest for 0.6 seconds (`cc-tty waiting to`): longer
than a held key takes to repeat, since a tab switch would stop the repeat. A button
of the band moves at once.

The session brought to the front counts as visited (`served`), whether the user
answers there or not: it leaves the queue, and the band's questions waiting no longer
name it, until its state changes. Leaving it does not put it back.

The mod decides on each key without awaiting anything: a key's hooks have 50 ms,
past which the key lands in the prompt box. A keypad digit that still reaches the
empty box is not typed. With a draft in the box, the keypad's digits alone type as
ever. The keys are the band's only while it shows, and for 1.5 seconds after it goes
away by itself, during which they are dropped; otherwise Claude Code gets them.

A question reached with the question key starts an answer chain (`waiting to
--answer`, `waiting/answering.json`). Once that session goes to work and no input was
seen for a second, the watcher takes the user to the oldest question left, and once
none is left, back to the session the chain started from. A user still at the
keyboard 10 seconds after answering stays. A turn that ends instead (the question
dismissed or chatted about), or the user gone elsewhere, ends the chain there.

### The automatic switches

With `auto_switch` on (`all`, or `questions` for `waiting` sessions alone; `off` by
default), the watcher waits until the user has been idle for the delay of the session
with the keyboard, when that session does not wait itself and its `auto_switch` is
not `off`. It then writes `waiting/pending.json` for the first session of the queue
that `auto_switch` lets it go to: from which session, to which, and when. The mod of
the session being left draws the seconds left and a spinner beside the session it
goes to, in the band's color.

Five seconds later, with no input since, the watcher focuses that session
(`present-surface`, AppleScript's `focus`), marks it visited and adds it to the
switches' trail (`waiting/trail.json`: the sessions the switches went through and
where the user stands, cleared once nothing waits). Any input in between calls it
off: a key or a mouse move (the idle time drops), a key typed in that session's
prompt, or a draft already there (`cc-tty waiting cancel`), which the mod knows
from the box's edits and one read of it as it loads, never polling the box. After a switch, or a
switch called off, the next one waits for the user to act and be idle again.

A switch with no input at all for 30 seconds after it is undone: announced 25 seconds
in with the same countdown, the watcher brings the user back to the session it left
and puts the other back in the queue, ringing its bell again. The first switch of a
trail remembers the session it left; once the queue is empty, the next idle spell
announces a switch back to it.

Walking a band shown all the time (`band` at `hint` or `above`) with `auto_switch` on
pauses the switches (`waiting to --pause`, as `waiting back --pause` and `waiting
forward --pause`): `waiting/by-hand`, whose last change dates the pause, so each step
restarts it. It ends by itself 10 minutes after the last step, or at `cc-tty
waiting resume`. Meanwhile both bands say `switches paused`, and offer `↻ Auto`
where the countdown would run: a button above the prompt, the keypad's `5` with a
`pad` layout.

`cc-tty waiting pause [DURATION]` holds every switch until then
(`waiting/paused-until`), `resume` lifts both pauses, `cc-tty waiting` shows the
pauses and the queue, and `cc-tty waiting log` what the watcher decided lately,
and why.

## Account of new sessions

A tab, window or pane cc-tty opens runs in Ghostty's environment, not in the
session's: a new Claude session there starts on the account a new terminal opened in
its directory would pick. Account switchers set `CLAUDE_CONFIG_DIR` where a tab's
shell, started for one command, never looks: a prompt hook (claude-switch's
`claude-acc init`, a `chpwd` function), direnv's `.envrc`, the shell's startup files.
So cc-tty asks: `direnv exec <dir>` prints `CLAUDE_CONFIG_DIR` when direnv is
installed, and, when it sets none, your `$SHELL` started interactively in the
directory (`-i`, so its startup files run) prints it. The tab's command pins what
they said (none: `claude` starts as is, on the default account, which
also covers switchers that swap the default account's credentials). A command
cc-tty runs in a tab or pane (`--run`, `run_in_terminal`, a dev server's pane) gets
the same account as its `CLAUDE_CONFIG_DIR`, so a `claude` it starts, or that you type
in the tab afterwards, runs on it. With claude-switch installed, tabs also run its
`claude` wrapper rather than the binary first on `PATH`. Switchers that only start Claude through their own command (`ccs`,
`mcc run`, an alias) have nothing to tell a new terminal: use the option below.

The plugin option **Open new sessions on this
session's account** (`same_account`, off by default; `/plugin configure`) starts it on
the account of the session opening it instead. Claude Code hands plugin options to
hooks only, so the `SessionStart` and `Stop` hooks record them with the session, where
`open-tab`, `split` and the hand-over read them: a change applies after the next turn.
`CC_TTY_SAME_ACCOUNT=1` (or `0`) in the environment overrides the option, also for
cc-tty run outside Claude. `restore` always resumes a session on its own account.

## Handing work over to another repository

The mod (`hand-over.ts` for this part) adds:

- a `hand_over` tool, whose description has Claude offer the hand-over when you ask
  for work in another repository. What Claude needs to know lives in the tools'
  descriptions rather than in the system prompt, which an organization's plugin may
  keep a person's plugins out of (`prompt.compose`);
- a guard on `Edit`, `Write`, `NotebookEdit` and `Bash`: when one is about to change
  another repository, it asks first, once for each repository a command line changes;
  so does `run_in_terminal` given a `directory` in another repository. Paths are taken
  with their `.` and `..` resolved.
  Reading a repository is no work to hand over: a `Bash` command line is read for the
  places it writes, following its `cd`, `pushd` and `popd` where bash does (those of a
  subshell, of a pipeline or of a list ended by `&` going away with it, those of a
  `{ … }`, an `if`, a `case` or a loop with what holds it), each command read past
  `VAR=value` and wrappers (`env`, `sudo`, `timeout`, `nice`, `xargs`, `uv run`,
  `npx`…; `env -C`): where a writing git command
  works (`commit`, `checkout`, `add`…, `stash` but `stash list`, `tag`, `branch` and
  `worktree` in their writing forms; `git -C`, `--git-dir`, `--work-tree`), where a
  package manager installs (`npm`, `pnpm`, `yarn`, `bun`, `uv`,
  `pip`, `poetry`, `cargo`, `go`; their `--prefix`, `-C`, `--cwd` or `--directory`),
  what a formatter rewrites (`ruff format`, `black`, `prettier --write`, `eslint
  --fix`, `--fix` or `--write` anywhere; nothing for `black`, `ruff` and `cargo fmt`
  under `--check`, nor for the first two under `--diff`), the paths `rm`, `mv`, `cp`,
  `mkdir`, `touch`, `chmod`, `ln`, `tee`, `truncate`, `patch`, `sed -i` and `perl -i` are given, and the
  file of an output redirection (`>& file` too, not `/dev/null`); text in quotes is no
  command, a substitution (`$( )`, backticks) is one, inside double quotes too. A
  repository in a temporary directory (`/tmp`, `$TMPDIR`: a session's scratchpad, a
  clone made there to read or try something) is left alone.

  A command that is neither one of those nor known only to read (`cat`, `ls`, `grep`,
  `git log`…) is judged by the session's model (`./bump.sh`, `make`, `npm run build`)
  when it concerns another repository: it runs there, or is given a path there
  (`tar -C ../api`, `--out=../api/x`). Where the program itself lies does not count, nor
  the script an interpreter runs: a tool kept in a repository does not work on it.
  One internal command, `cc-tty roots`, finds the repositories of all the paths at once,
  and nothing is judged for those of the session's own.

  The guard is a courtesy, not a boundary (Claude Code's permissions decide what may
  run): it does not see what the text does not say. A word holding a variable or a
  command's output (`rm "$dir"/x`, `` cd `pwd`/x ``) is skipped, and so are a `cd` made
  by an earlier call and what `eval`, `bash -c`, `make`, scripts, aliases and functions
  do elsewhere than in the folder they run in.

Before asking, the mod (`context.ts`) looks for the answer in the conversation: it has the
session's own model read it (`$.model.fork`: the session's last request again, with one
question after it), so your messages, your `CLAUDE.md` and the summary of what was
compacted all count. It goes by what you mean, in whatever words and language.

- You said to do all the work in this tab, or asked Claude to work on its own ("handle
  it all", "don't disturb me") without naming another tab: no question, for any repository. It holds until you write again;
  the next change to another repository then reads the conversation anew.
- You said to do this repository's work here: no question for it, as after "Keep working
  here".
- You said it goes to another tab: the question is asked, with that tab first.
- Anything else, a reading that fails or one that takes more than 15 seconds: the
  question is asked. Asking for a change in a repository does not say where it is made,
  nor does auto mode.

The same request judges a command: it is given the command (its first and last 4,000
characters when it is longer) and one more word, for a command that changes no file git
follows or would follow there, nor its history: one that reads, tests, builds into ignored
files or deploys. That command runs, unasked. So does one the model cannot tell about, and
one whose judgment fails or takes more than 15 seconds. Otherwise what you said of the
work there is followed, as above. The next command is judged anew. A judgment takes about
a second with Claude, about five with Codex.

A repository already kept here, a subagent's call and a session nobody can answer in
(`claude -p`) have nothing read. Neither does a repository whose work you just sent to a
tab: changing it from this session asks, until you write again; a command there is still
judged, and runs when it changes nothing.

Answer "Keep working here" and neither asks again for that repository in this session,
until an hour goes by without the session touching it; another repository gets its own
question. Answer "Keep working here, for every repository" and none is asked about again,
for the whole session. The choice is kept with the conversation (`$.state`, declared in
`types/cc-tty.d.ts`): a reload of the plugin, a resume or a restore keep it too. Tool
calls made together on one repository share one question.

Ask for the work in another tab afterwards ("do it in a new tab", "send it to the api
tab") and that wins: Claude passes `where` to `hand_over`, which puts that answer first
in the question (still asked: a new tab starts a session on Claude's text, and `where`
is Claude's word) and forgets "Keep working here" for that repository, so the next
change to it from this session asks again. Chosen for every repository, it holds on for
the others, and for that one too unless its work went to the tab.

The question shows the whole task that would be sent: a new tab starts a session on
every word of it. Claude Code refuses a question of more than about 2,000 characters:
a longer one shows its start and its end, and the whole text is written in the
conversation, above the dialog. The task itself, in a new tab's prompt as in the message to an open tab, starts with a line
saying which session it comes from and that the user did not type it there.

The question (Claude Code's own dialog, each option saying what it leads to) offers,
depending on what runs:

- **Keep working here**, first: what Claude Code does without the plugin. A question
  dismissed counts as this answer; one Claude Code could not show does not: `hand_over`
  is refused, and Claude asks you how to proceed.
- **Keep working here, for every repository**: the same, for the whole session. Not
  offered when you asked for a tab.
- **Send to an open tab**: the Claude sessions already open on that repository (any
  account) are listed, with the Codex tabs that can take a task (below); the prompt is delivered to the one you pick, as a message from a
  peer session, and its Ghostty tab comes to the front. Claude Code finds a session by
  its id only among those of its own account: one of another account gets the task,
  and later its reports go back, at the socket that session listens on
  (`cc-tty address`), tried once the id fails.
  The sessions that already worked on a task with this one come first, the first of
  them recommended, before the list is cut to four: the session this one sent a task
  to, that sent it one in a task message, or that sent it a report, all within the
  last day; and, with no limit, the session whose hand-over opened this tab (this
  tab's `CC_TTY_HANDED_OVER_BY`) and a session opened in a new tab for a task of this
  one (its own `CC_TTY_HANDED_OVER_BY`, which `cc-tty route` reports as
  `handed_over_by`). A report's sender is told by the pid in the envelope's address
  (`uds:…/cc-socks/<pid>.sock`), and counts only for a session known to have started
  before the report. The others keep `route`'s order, and the question is asked all the same.
- **Open a new tab**: Claude Code's dialog takes four choices at most, so with a tab
  already open on the repository this one stands for both agents and asks next, Claude
  or Codex. With Claude, a session named after the repository (`claude --name api`;
  `api2`… when the name is taken) starts with the prompt.
  With the `parent_in_name` option on (off by default), the session handing the task
  over comes first (`web > api`, `web > api2`…), by its name, else its repository's.
  On the handing session's own repository (the same root, a worktree of it included;
  outside any repository, the same directory) the new one takes the repository's name
  alone all the same, and so does any tab opened without a hand-over. When the session
  handing the task over has Remote Control on, the new one starts with it too, under
  its name (`--remote-control=api`).

- **An open Codex tab** is offered with the Claude ones when its conversation is
  [known](#one-list-of-names), Codex's daemon answers and no turn is at work in it. The
  task becomes the conversation's next turn (`turn/start` on the daemon,
  `cc-tty start-turn`), which the tab shows and works on. It counts as handed over once
  the daemon answers with the turn it started; otherwise the tab is said unreachable
  and the question asked again without it. A Codex tab that cannot take a task now, one
  on a server of its own (`--no-daemon`, `-c`, `--profile`) included, is only mentioned.
- **Open a new Codex tab** starts Codex CLI in the directory shown, with the
  approved task as its initial prompt. Even when Claude suggests Codex first
  (`where: "codex-tab"`), you must confirm. If launch fails, cc-tty asks
  Claude to check with you before proceeding. Ghostty can open a tab even when
  Codex fails to start. Check the task in that tab and follow its progress there.

Codex cannot report back, from a new tab or an open one, and Claude is told so.

An answer typed in your own words instead of a choice, to this question as to the
others the mod asks, refuses the tool call that raised it and gives Claude your words:
nothing is handed over, started or remembered, and Claude acts on what you wrote.

For a Claude recipient, the task ends with how to keep the session that handed it over posted: the
`report_back` tool, with that session's id, a status and a short report, at each
important step (`progress`), when it needs a decision there (`needs-decision`) and once
done (`done`). The tool delivers each report there (`$.session.send`), as a message:
that session tells you about it, brings a decision to you, and once the task is done
goes on with what depended on it. The plugin is enabled per Claude config
directory: a session of the same account has the tool.

`report_back` delivers only to a session that handed this one a task, whatever id the
model gives: one named by a task message the plugin itself sent from another session
(its `session.receive`: the message starts with the hand-over's heading and comes from
the plugin's own send; a message a model wrote, a report or a relay's event does not
count), or the one a new tab was opened for (`open-tab --handed-over-by`, which the
launcher exports as `CC_TTY_HANDED_OVER_BY`). The first are kept with the
conversation (`$.state`), so a resumed session keeps them, for a day after the task
came or the last report was delivered. The plugin's name on a message is the sending
session's claim: this keeps one user's sessions from reporting to the wrong one, and
is no protection against another program of the same user.

Worktrees count as their main repository. If anything fails before you answered, the
mod lets the tool call through: it never blocks your work. Once you chose a new tab,
a tab that fails to open (or does not open in time) refuses the call instead, and
Claude is told to ask you: the tab may still open, and the work would be done twice.

### In a Codex session

The Codex plugin's `PreToolUse` hook (`codex_guard.py`) guards Codex's shell commands
and patches the same way, with the places a command line writes or may change read by
`bash_targets.py`, the Python twin of the mod's `bash-targets.ts`, and those of a
patch from its `*** Add File:`, `*** Update File:`, `*** Delete File:` and `*** Move to:`
lines. Codex lets a hook neither ask nor open a dialog: the hook refuses the call, and
its reason tells Codex what to do.

- Nothing settled: make no change to that repository, and ask you in one short question
  where the work goes, offering the tab open on it first, keep working here, keep
  working here for every repository, a new Claude tab or a new Codex tab. Your answer
  is a message: the next attempt reads it.
- A tab said: when your last message chose it in answer, hand the task over (`cc-tty
  open-tab`, `--agent codex` for Codex; `start-turn` for an open Codex tab; for an
  open Claude tab, `cc-tty focus` and the task given to you, as nothing else can send
  it one), otherwise ask, that tab first. The repository then counts as sent away for
  that conversation, until you have its work done here.

The conversation is read by one ephemeral request, `codex exec --ephemeral
--ignore-user-config --disable hooks --disable plugins -s read-only`, in an empty
folder, on your Codex account and the session's model, given your messages and
`AGENTS.md` instructions from the conversation's file and the same question and words
as the mod's. It runs no tool, hook or plugin and keeps no conversation. It is read once
until you write again (`UserPromptSubmit`), and with each command to judge. A reading that fails, takes more than 15
seconds or gives no word asks once, telling Codex the command of each choice so that
it follows your answer itself; once you have written since, a reading that fails
again lets the call through, as a failed judgment always does. What is settled is kept per conversation
(`codex-guard.json`), with the same durations as in Claude: an hour without touching a
repository kept here, the whole conversation for every repository, once you answered
the question so. A subagent's call, a review's, one in a temporary directory and a
`codex exec` session's are let through, and a failure of the hook lets the call
through. A task Codex hands over gets no report back.

The `hand_over` plugin option turns the question off: `here` never asks (no `hand_over`
tool, no guard: the work stays in the session, as without the plugin), `terminal` asks
only in sessions running in a supported terminal; `ask`, the default, asks in every session.
Codex sessions follow the option as the last Claude mod to speak recorded it.
`report_back` stays either way: a session takes tasks whatever its own option.

## Commands to watch or answer

Inside a supported terminal, the mod also adds a `run_in_terminal` tool, whose description says
when to use it: before running a command that keeps running (a dev server, a
watcher, `tail -f`), that you will want to watch (a long build, a deploy), or that
needs you (a login, a password, an interactive tool), Claude asks where it should
run: **Run it here** first (what Claude Code does without the plugin), **Pane on the
right**, **Pane below** or **New tab** (each remembered and restored like any tab
cc-tty opens).
It is no way around a refusal: a command Bash refused (a permission rule, a hook, a
worktree's isolation) stays refused, and a command that ends quickly and whose output
Claude needs (a `git` command, a cleanup script) stays with Bash.

A guard on `Bash` asks the same when Claude runs a typical such command directly
(`npm run dev`, `docker compose up`, `tail -f`, `ssh host`, `gh auth login`,
`make dev`, `tsc --watch`, an interactive `claude`…). It reads each command of the
line (after `&&`, `;`, a newline, inside `( )`, `$( )` or backticks, after `then`),
past `VAR=value` and wrappers (`env`, `sudo`, `nice`, `uv run`, `npx`…), its program
by name whatever its path. Text in quotes, heredocs and comments do not count, nor does a `--watch` among
the words `grep`, `echo` or `git` are given, or after a bare `--` (but for `npm`,
`pnpm`, `yarn`, `bun` and their kin, which hand these words on).

A command that ends by itself is let through: `--help` or `--version`,
`--watch=false`, anything under `timeout`, `ssh host cmd`, `docker compose up -d`,
`tail -f log | grep -m1 ready`, a login reading its secret from stdin, `claude -p`,
`claude --bg`, `claude`'s subcommands (`claude mcp list`), a wait whose output Claude
needs (`gh pr checks --watch`, `gh run watch`). So is a command Claude runs in the
background: it stays out of the way, and Claude reads its output. "Run it here" is
remembered for that command in this session.

Two more options adjust the commands the guard knows, each entry the first words of a
command, compared word by word past the wrappers: `run_commands_also` adds some
(`just serve` covers `just serve --port 3`, not `just serve-docs`), `run_commands_never`
takes some away (`ssh`); `run_commands_never` wins over `run_commands_also`. Set them
in `/plugin configure cc-tty@cc-tty`: `claude plugin configure --values-stdin`
reads strings only, not lists.

The `run_commands` plugin option (`/plugin configure`) answers for you: `here` (as
without the plugin: no question, no `run_in_terminal` tool), `pane-right`, `pane-down`,
`pane-left`, `pane-up` or `tab`; `ask`, the default, asks. When the request says where
("on the right", "in a new tab"), Claude passes it as the tool's `where`, which wins over
the option. It skips the question only for a command the `Bash` guard above knows
keeps running or needs you: for any other, `where` is Claude's word alone, so the question
is still asked, that place first. Set to a place, the option asks nothing either way.

`where` and `run_commands` pick the place, never whether the command runs: that stays
Claude Code's decision for the same command run with Bash. The mod answers
`run_in_terminal`'s permission check (`tool.check`) with Claude Code's verdict on
`Bash(command)` (`$.tool.check`), or on `Bash(cd 'directory' && command)` when the tool
is given a `directory` that is not the session's own, so that leaving the working
directories is judged as it is for Bash. It serves the tool only once the call is
allowed (`tool.run`): a command your rules allow runs unasked, one Claude Code would
ask about brings its permission dialog first (refused where nobody can be asked), one
a deny rule covers never starts. Under the sandbox, an allow that no rule of yours
gives is asked about too: a pane runs outside the sandbox. What is decided for the tool
itself counts first: a refusal stands, and so does a question a rule, a `PreToolUse`
hook, a setting or another plugin raises on `mcp__cc-tty__run_in_terminal`, unless
Bash's verdict on the command is a refusal. For a command Bash would ask about, the
mod hands up Claude Code's own question on the tool, as it heard it: in auto mode, the
classifier settles it as it does a `Bash` call. A question the mod wrote itself is
yours, which the classifier never settles: it asks one only under the sandbox, and
when a rule allows the tool but not the command.

That verdict is a query, which runs no `PreToolUse` hook. So before a pane or a tab
starts the command, the mod hands the same line to a `Bash` call of its own
(`$.tool.call`) that it answers itself, nothing run: the `PreToolUse` hooks set on
`Bash`, and other plugins' hooks, see the command as they see one Bash runs. One that
refuses it stops it, one that rewrites it has the pane run the line as rewritten, and
a question one raises is put to you by the mod (Claude Code opens no dialog for a
plugin's own call). A `PreToolUse` hook that allows a command does not spare the
permission dialog here, and auto mode's classifier is not asked: a question is yours
to answer. The `Bash` guard acts once Bash's own check
has let the command run (`tool.run`), and stays out under the sandbox.

## Commands Claude runs without asking

While one of the skills is active, Claude runs these cc-tty command lines without
asking, and no other: `ps`, `focus`, `next` and `doctor` with any arguments, `waiting`,
`waiting log`, `waiting resume`, `waiting pause` with or without a duration, and,
written exactly so, `list`, `list --all`, `list --since 72 --all`, `list --scan`,
`list --closed`, `list --closed --all` and `list --since 168`. None opens or closes a
tab or a pane, or runs a command in one: `focus` and `next` bring a tab to the front,
`waiting pause` and `waiting resume` hold and release the automatic switches (`resume`
also starts the watcher when it is not running), the others only read (`list` shows
Claude an excerpt of each interrupted session's last prompt and reply, of its own
account's sessions only). `open-tab`,
`open-tabs`, `split`, `restore`, `close`, `setup`, the other `waiting` actions and any
other `list` line (a name, `--repo`, `--config-dir`…) meet Claude Code's permission
prompt, which shows the whole command line, unless a rule of yours allows them. A
skill's pre-approval ends at your next message after the turn that invoked it.

## Driving the terminal

The terminal is driven through one backend per terminal and platform
(`src/cc_tty/terminals/`): a `Backend` opens tabs, windows and panes, brings a
terminal to the front, closes it, and reads the windows' tabs and the focused title.
A terminal is supported once it has one. Ghostty is the reference terminal
(`terminals/ghostty/`), on macOS and Linux; another terminal, or Windows, is another
backend, picked at run time.

### macOS

Ghostty 1.3+ has an AppleScript dictionary: windows, tabs (in order), terminals (with
their title and working directory), and commands to create a window, a tab or a split
running a given command, to focus and to close a terminal. cc-tty runs its scripts
with `osascript`, passing every value as an argument rather than in the script text.
AppleScript launches an application it sends a command to: every script but the one
opening tabs starts with `if application "Ghostty" is not running then return ""`, so
reading the layout (the hooks' snapshot, the watcher), focusing, closing or splitting
leaves a Ghostty you quit closed.

- Restoring creates a window running the first session, then one tab per other session.
- A session's terminal is found by its title (Claude Code shows the session name in
  it), else as the only terminal in the session's directory.
- macOS asks once (System Settings > Privacy & Security > Automation) before your
  terminal may control Ghostty. `macos-applescript = false` in Ghostty's config turns
  AppleScript off, and cc-tty with it.
- A split opens beside the calling session's terminal, whichever tab is selected,
  then gives the focus back to the terminal that had it. When that terminal cannot
  be told (no title or directory of its own), the split fails and opens nothing;
  from outside any session, it splits the focused terminal.
- A script that fails or does not answer within 30 s ends the command with one line
  (a refused Automation permission is named), and `close` then leaves the session
  recorded as running.
- Process information comes from `ps` (there is no `/proc`): one per process, or,
  for a poll looking at many (the watcher, a tab's launcher, `signal`), one table of
  every process. Claude Code's `procStart` cannot be compared with what `ps` gives,
  so an entry of its live sessions counts only if its process is not younger than
  the entry: after a crash and a reboot, its pid may name another process.

### Linux

Ghostty on Linux has no AppleScript; verified on Ghostty 1.4 (GTK):

- `ghostty +new-tab --surface-id=ID -e CMD` runs CMD in a new tab of the window of
  terminal ID, whichever window has the focus, after that window's selected tab. So a
  tab asked for from a session goes to that session's window, even when the user moves
  to another window while it opens; the session's surface is presented first
  (`present-surface`), once, so that the tab opens next to it.
- A freshly opened window does not reliably get focus. So restoring opens a new window
  whose first tab runs a bootstrap script: the tab opens its sibling tabs in its own
  window (`--surface-id` its `$GHOSTTY_SURFACE_ID`), brings itself back, then resumes
  its own session.
- Tabs are lazy: a tab's process starts only once the tab is shown. A new tab shows as
  it opens, until the next one does, so each keeps it for a moment before the next one
  opens.
- A session's tab is found through the `GHOSTTY_SURFACE_ID` of its process
  (`/proc/<pid>/environ`); `focus` presents that surface.
- The D-Bus `split-*` actions of a window take no command: a new pane runs the
  `command` of Ghostty's config. So `cc-tty setup`, which the `SessionStart` hook
  runs in a session started in Ghostty, adds, once, an include of a file
  cc-tty owns (`config-file = ?~/.local/state/cc-tty/ghostty-pane.conf`). For
  a split, cc-tty writes the session's command to a pending script
  (`pane-pending.sh`, with a deadline), points `command` at a dispatcher
  (`ghostty-pane.sh`), reloads the config (D-Bus `reload-config`), brings this
  session's pane to the front, splits its window, waits for the pending script to be
  taken, then empties `command` and reloads again; a script no pane took within
  10 s is taken back and the split fails. The dispatcher takes the pending
  script by renaming it and runs it in a login shell, unless its deadline is past;
  with nothing pending it gives a login shell. A lock keeps two splits apart; a tab
  you would open in that instant would start the session instead of the pane.
- A split killed midway (its terminal closed, the mod's time limit, a shutdown)
  leaves `command` set: new terminals then get the dispatcher's login shell, never a
  stale command. The `SessionStart` hook and `cc-tty setup` put the idle config
  back when no split runs, and `cc-tty doctor` warns about it.
- Every `gdbus` and `ghostty` call has a time limit (5 s for `gdbus`, 10 s for
  `ghostty +new-tab` and `+new-window`), and the split and tab locks are given up
  after 30 and 45 s: a frozen Ghostty makes `split`, `open-tab`, `open-tabs` and
  `restore` fail with one line rather than wait.
- A split then brings back the tab that was in front before it, when cc-tty can
  tell which surface it is: the active window's title is its selected tab's, matched
  to a named Claude session or a command tab (`▶ name`). Neither D-Bus nor AT-SPI
  gives a tab's surface, so a plain shell tab, or a title several tabs share, stays
  behind.
- Which window object (`/com/mitchellh/ghostty/window/N`) holds the active pane comes
  from the accessibility tree (AT-SPI, over the accessibility bus), whose windows
  come in the same order. With a single window, it is not needed. cc-tty reads
  it with its own D-Bus client (`ghostty/a11y.py`, under a millisecond per look),
  asking only Ghostty: libatspi would open a direct connection to every
  application, which at-spi2-core before 2.62 never releases, and gnome-shell would
  spend its frames on the dead ones.
- The included file also turns off Ghostty's "configuration reloaded" toast
  (`app-notifications = no-config-reload`).

New tabs run Claude by its path: claude-switch's wrapper when installed, else the
`claude` the current session runs, since a login shell may find another one.

## Session identifiers

Session records identify their agent. Existing Claude Code records keep their file
names and identifiers, including when the agent field is missing. The `codex_`
prefix is reserved for Codex session keys, so a matching conversation ID cannot
overwrite a Claude Code record. Only the native ID goes to the agent. cc-tty skips
records with unknown agents or conflicting keys and logs them in `rejected.log`
in the state directory.
