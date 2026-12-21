# The band of your sessions

Once a second session is open in the terminal, each Claude session shows the band, the
list of your sessions: at the right end of the line under the prompt, where Claude
Code shows its modes, the sessions before and after this one; on the row below, the
sessions at work, the questions waiting and a dot per session. Walking the band is
going from session to session with its keys.

<img src="media/band.svg" alt="The band under the prompt: the sessions before and after this one, 3 sessions working, a question from api, a dot per session" width="760">

## What it shows

- **A dot per session**, the full `●` the session shown: a heavy orange `⭘` asks
  you something (a question, a permission, or an answer that waits on you, with
  `classify_answers`), a dotted green `◌` finished its turn and
  waits for a prompt, a heavy red `⭘` is at work, a grey `○` has not told its state
  yet. Past 20 sessions, the band counts them instead: `3/25`.
- **The session picked and its neighbours**: the name of the session shown, between
  the ones before and after it, with the keys that reach them.
- **The questions waiting** in the other sessions, in orange: `? api, web (Ctrl ↑)`,
  the oldest first, three named at most, then `+N`. A session you have been to leaves
  the list, answered or not, until it asks again; its dot stays orange while it
  waits.
- **How many sessions are at work**: `3 sessions working (Ctrl ↓)`, the session shown
  included, a session asking a question counting as at work. A single one shows only
  when it is another session: `1 session working (Ctrl ↓)`.
- **The countdown of an automatic switch** (`auto_switch`), by the session it goes to.

## Codex activity

### Shared daemon

Launch `codex` normally. On the first trusted SessionStart the installed plugin
adds `status_line_provider = { server = "cc-tty", tool = "statusline" }` under
`[tui]` in `$CODEX_HOME/config.toml` unless a provider is already configured.
This takes effect on subsequent launches. A marker under the cc-tty state
directory records setup per Codex home so clearing the setting stays effective.
Use `/statusline` for existing clients or if automatic setup was skipped.
Trust the plugin hooks for activity updates. Tested with Codex 0.178.0.
Each refresh records the displayed thread ID, repository name and timestamps
under `codex/shared` in cc-tty's local state, scoped by a hash of the Codex home.
Hooks update the turn ID and activity. No snapshot, account details, prompt or
transcript is saved there. Hook events alone cannot put a thread in the band.
A thread disappears after ten seconds without a refresh on the next read.
A stalled client reappears when it refreshes again.
Each provider refreshes a separate file for each displayed thread. These files
and the activity journals remain until you clear `codex/shared` in the state
directory. Even after a long pause, a pending approval can reappear.
A daemon restart clears the displayed activity. The server process ID and
start time distinguish daemon lifetimes and never identify a client tab.
Each daemon writes to its own files so a late update cannot replace newer data.
Each hook appends its turn ID, activity and timestamps to a per-thread journal.
The footer reads new records and replays the journal if an older event arrives late.

A Codex footer shows the same list as the band of the Claude tabs, under the same
names and in the same order: the watcher's, which the footer starts when none runs.
Until it does, the footer shows the threads displayed in the same Codex home, in
thread ID order. When several tabs may be the one showing the footer's own thread, it
shows the list without saying which session is this one. The
footer assumes 60 columns.

A turn's state shows on the tab that displays its thread. A finished turn rings the
tab and joins the queue of the sessions waiting for you, as in Claude Code; so does an
approval, once it has been pending for 2 seconds. See
[how it works](how-it-works.md#sessions-waiting-for-you).

For [`cc-tty codex`](cli.md#codex), each status line read associates the displayed
thread with a random launch ID encoded as an ordered list of built-in status
line items. The provider removes this prefix before rendering the requested
fields or the default layout. Until the provider starts, the native footer may repeat items.
cc-tty checks the
foreground client, process start, terminal device and Ghostty surface. It
keeps one private file per launch under `codex/clients`, with those identifiers,
workspace, Codex home, server and refresh time. A later launch removes files
older than a day for clients that have exited. A binding expires after four
seconds without refresh. Each focus waits up to 2.5 seconds for a fresh read.
When the thread changes or no unique binding can be confirmed, navigation
skips the target. Activity remains visible during the usual ten-second window.

Use `cc-tty next` to visit a pending approval from another terminal.
Before an automatic switch, cc-tty checks for input and changes to the
displayed thread, activity and process. These checks and Ghostty's focus
command are separate operations. A change after the last observation
cannot cancel a command already being dispatched.

### Local sessions

With the [optional Codex hooks](../README.md#optional-codex-cli-tracking),
both session bands and `cc-tty waiting` show the same Codex session name
as `cc-tty ps`. Use that name for `focus`. Use `cc-tty next` from
a shell to visit the oldest unvisited approval or question, then finished
turns, across both agents.

- `UserPromptSubmit` marks a turn working. `PermissionRequest` marks a
  possible approval. Another hook can decide before Codex shows a dialog,
  so this indication is for manual visits only. cc-tty never decides.
- `PostToolUse` indicates progress and clears the approval. Codex does
  not identify a tool call on the request, so parallel tools can clear
  that indication early. When no progress event follows a response,
  it can remain until a new turn, completion, interruption or exit.
- `Stop` marks completion. `Interrupt` clears activity. Text and other
  events never count as requests. Events need a turn ID and a live,
  registered interactive process. When another hook continues a turn
  after `Stop`, the next observed activity replaces the completion.

The automatic switches follow the Claude plugin's `auto_switch` and
`auto_switch_delay` [options](configuration.md#plugin-options): with `all`, they go to the
completed turns of Codex too, never to a possible approval. They stay off as long as
the Claude plugin has never run on the machine. After its first turn starts,
`cc-tty waiting start --session codex_UUID --auto-switch all` (or `off`) decides for
one session alone (use the full ID from `ps --json`). The watcher still
needs an identifiable focused session that allows switches. Codex can set
a title unrelated to its session name, so switching away from it and
detecting visits by title can be unreliable. With the Codex plugin, choose **cc-tty** in
`/statusline` for the session band. It replaces the default footer. On the left,
the provider keeps configured model, reasoning, directory and context percentages
in order when available. Codex 0.178.0 omits Git branch and pull request number
from its snapshot. The right side shows neighbours and the current session above
the working count, pending questions and dots. Short names or counts take over
as space runs out. Without a matching session and at least one neighbour,
only available left fields remain. Codex refreshes about once per second.
Use the sessions skill or enable keyboard navigation.
If the provider fails, reselect it in `/statusline` or choose **Default status line**.

### Codex keyboard navigation

Start each client with `cc-tty codex --keys` in Ghostty on Linux or macOS
(1.4+ on macOS). Enable cc-tty in `/statusline` and trust the activity hooks.
Use the local shared daemon directly, outside terminal multiplexers.
Omit `--keys` to disable the relay. The flag must come first.

While the two-line band is active, Ctrl+Left and Ctrl+Right cycle through
tracked sessions in display order. Ctrl+Home and Ctrl+End jump to the ends.
Ctrl+Up finds the next waiting session and Ctrl+Down the next working one.
A missing destination leaves you in place.
The relay can take up to four seconds to detect that updates stopped.

These keys take precedence over word movement even inside dialogs and
editors while the band is active. Codex does not report those modes.
With one session, keys go to Codex as usual. The relay uses a private
pseudo-terminal for Codex and forwards other input and bracketed paste
without recording it. Repeats during a switch are coalesced.
Only the standard Ctrl sequences (CSI 1;5 followed by A/B/C/D/H/F)
are recognized. Alternative encodings and custom mappings are unsupported.
Mission Control on macOS and desktop or terminal shortcuts may intercept
the keys first. Check those bindings if nothing happens.

## Keys

Typed at the prompt, with the keys the `keyboard` plugin option picks: with a modifier, even with a draft in the box; the keypad's keys alone (`pad`), in the empty box only.

| `ctrl-arrow` (default) | `shift-arrow`, `alt-arrow` | `pad`, `ctrl-pad`, `shift-pad`, `alt-pad` | Takes you to |
|---|---|---|---|
| Ctrl+← Ctrl+→ | Shift or Alt with ← → | `4` `6` | the session before or after, round the list |
| Ctrl+Home Ctrl+End, Alt+← Alt+→ | Shift or Alt with Home, End | `7` `9` | the first or the last |
| Ctrl+↑ | Shift or Alt with ↑ | `0` | the questions waiting, one after the other |
| Ctrl+↓ | Shift or Alt with ↓ | `1` | the next session at work, round them: to follow your agents |
|  |  | `5` | the automatic switches again, after walking by hand (with the arrows, the band's ↻ Auto) |

- With `ctrl-pad`, `shift-pad` or `alt-pad`, the keypad's keys need that modifier. The
  band names the keys of the option's choice; the others type as ever.
- Hold a key down to run along the list, the session picked shown between the
  arrows: its tab comes to the front once you let go. A key typed as the band goes
  away is dropped, not typed. While no band shows (this session the only one, no
  switch announced), the keys are not the band's: they do what they do without it.
- Answer the question Ctrl+↑ took you to and you go on to the next one waiting, then
  back where you were once none is left; a question you dismiss, or chat about, keeps
  you there.

### Keys that may not reach Claude Code

- Ghostty binds Alt with the digits to its tabs (`goto_tab`) and Ctrl+0 to
  `reset_font_size`; with Num Lock on, Shift turns the keypad's digits into arrows.
- Ghostty binds Shift with the arrows to `adjust_selection`, and Shift with Home and End
  to scrolling: with `shift-arrow`, unbind them in Ghostty's config
  (`keybind = shift+arrow_left=unbind`, …).
- Ctrl+Alt with the arrows never reaches Claude Code: Ghostty moves between panes with
  it, GNOME between workspaces.
- macOS binds Ctrl with the arrows to Mission Control and Spaces by default: the
  default `ctrl-arrow` may never reach Claude Code there. Turn those shortcuts off in
  System Settings > Keyboard > Keyboard Shortcuts > Mission Control, or pick
  `alt-arrow`. Not yet verified on a Mac.

Unbind them, or pick another `keyboard` choice.

## Options

- **`order`**: as the terminal's tabs, window by window, the panes of a tab together
  (`tabs`, the default); the sessions waiting for you first (`waiting`: questions and
  permissions, then finished turns, each the longest waiting first, then the sessions
  at work); by start (`oldest`, `newest`).
- **`band`**: at the right end of the line under the prompt, keys only (`hint`, the
  default); on a line of its own above every prompt, with buttons to click (`above`:
  `[cc-tty] ○●○ (Ctrl ←) ◀ api web docs ▶ (Ctrl →)`); above the prompt only around
  automatic switches (`switches`).
- **`keyboard`**: the keys above.

## Taken to them once you are idle

Turn on `auto_switch` (`all`, or `questions` for questions and permissions only; `off`
by default) and, once you have touched neither keyboard nor mouse for a few seconds
(`auto_switch_delay`, 3), the band counts down 5 seconds to the next session waiting
for you, then takes you there. With `band` at `above`, in `api`, `web` asking a
question and `docs` done:

> [cc-tty] ●⭘◌ (Ctrl ←) ◀ docs api **web ▶ (Ctrl →) ⠋ 5s** ? web (Ctrl ↑) &nbsp;&nbsp; *web waits for your answer · any key stays*

- Any key or a mouse move calls it off, and a draft in the prompt keeps you where you
  are. A key pressed always counts as being at work; the mouse only when it really
  moves, not when it is nudged.
- It never leaves a session that asks you something, never switches while another
  application has the focus, and switches once per idle spell: the next waits until
  you have done something and stopped again.
- Once none is left, it brings you back to the session the first switch took you
  from. Do nothing in the
  session it took you to for 30 seconds and it takes you back to the one you were in:
  you did not see it, so it rings again and waits for you.
- Walking the band yourself pauses the switches, which the band says (`switches
  paused`). The pause ends by itself 10 minutes after your last step; to switch
  again sooner, press the band's **↻ Auto** (above the prompt), the keypad's `5`
  (with a `pad` layout) or run `cc-tty waiting resume`. Not now? `cc-tty
  waiting pause 1h`.
- The switches need GNOME on Linux (or macOS) to tell that you are idle.

How the band and the switches work underneath (the watcher, the queue, the files the
mod reads): [How it works](how-it-works.md#sessions-waiting-for-you).
