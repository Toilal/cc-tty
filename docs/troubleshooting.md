# Troubleshooting

Start with `/cc-tty:doctor` in Claude Code (or `cc-tty doctor` from a shell): it
checks the terminal (Ghostty), Claude Code, the accounts, the
[watcher and the mod](how-it-works.md#how-cc-tty-works), and says what to do
about each warning. Its output masks your home directory and emails, so it can be
pasted into an issue as is.

The fixes below that run `cc-tty` need the CLI on your `PATH`
(`uv tool install cc-tty`); without it, ask Claude ("are my automatic switches
paused?", "what did the watcher decide?"): the plugin's skills run the same commands.

## Symptoms

| Symptom | Cause | Fix |
| --- | --- | --- |
| No band under the prompt | a single Claude session in the terminal; a session outside a supported terminal (Ghostty); `band` set to `switches`, which shows it only around automatic switches | open a second session in the terminal; set `band` to `hint` or `above` ([options](configuration.md)) |
| No band at all, no session names, no hand-over | a Claude Code older than 2.1.332, or the plugin not loaded in the session | update Claude Code, then `/reload-plugins` |
| The band's keys type characters, or do nothing | Ghostty, GNOME or macOS keep them for themselves ([the keys](band.md#keys-that-may-not-reach-claude-code)) | unbind them, or pick another `keyboard` |
| A new tab stays empty | Ghostty starts a tab's process only once the tab is shown | select the tab |
| A new tab's session runs on the wrong Claude account | a new tab starts on the account a new terminal would pick in its directory ([details](how-it-works.md#account-of-new-sessions)) | turn on `same_account` to use the account of the session opening it |
| `run_in_terminal` asks before every command, in auto mode too, though `Bash` is allowed | an organization's security plugin (`cc-plugin-sec-default` among them) keeps a person's plugin from loosening Claude Code's question on the tool: its question then goes to you, not to auto mode's classifier, and "always allow" is not kept | allow the tool itself: `"mcp__cc-tty__*"` (or `"mcp__cc-tty__run_in_terminal"`) in `permissions.allow`. The command still meets what Claude Code decides for it as a `Bash` call |
| `run_in_terminal` asks before a command in auto mode, while a rule allows the tool | the command is one Claude Code would ask about as a `Bash` call: with the tool allowed, the question is cc-tty's, which auto mode's classifier does not settle | allow the command for `Bash` (`"Bash(npm run dev:*)"`), or drop the rule on the tool: its own question then goes to the classifier |
| A `claude` started in a named tab keeps its default name until its first answer | its command is one cc-tty cannot add `--name` to (a variable, a redirection, several commands), and Claude Code applies a `/rename` only once the session is idle | give `claude` a `--name` in the command |
| No automatic switch | `auto_switch` is `off` (the default); the desktop cannot tell that you are idle (GNOME or macOS needed); switches paused (`waiting pause`, or for 10 minutes after walking the band yourself); another application has the focus; a draft in the prompt | `cc-tty waiting` tells whether they are paused, `cc-tty waiting log` what the watcher decided and why (or ask Claude) |
| No 🔔 in a tab's title | `notify` is `questions` or `off`; the session does not run in Ghostty; Ghostty's `bell-features` leave out `title` | set `notify` to `all`; put `title` back in `bell-features` |
| `restore` finds nothing | the sessions started before the plugin was installed; they stopped over 24 hours ago; they were closed on purpose (`/exit`, a closed tab or window) | `--scan`, `--since HOURS`, `--closed` ([restoring](cli.md#restoring)) |
| `ps` shows `-` as a session's state | the session has not reported a state since the plugin loaded in it (started before it, or not changed state yet) | `/reload-plugins` in it, or restart it; it shows once its state changes |
| macOS: nothing opens | macOS was not allowed to let your terminal control Ghostty | System Settings > Privacy & Security > Automation: allow your terminal to control Ghostty; keep Ghostty's `macos-applescript` enabled |
| Claude Code reports that the plugin's hooks fail, `python3` not found | no `python3` on the `PATH` Claude Code runs its hooks with | install Python 3.9 or newer (on macOS, the Xcode Command Line Tools' is enough) |
| `waiting log` ends with `watcher gave up` | ten ticks in a row failed (Ghostty or a bus not answering, a state file that cannot be written) | the traceback is in `waiting/watch-error.log` in the [state directory](configuration.md#state-directory); the next session that changes state starts another watcher, `cc-tty waiting resume` too |
| A session, a tab or a state is missing from every list | a state file that cannot be read counts as absent | `rejected.log` in the state directory names the file, once per version of it |

## What `doctor` reports

Every line `doctor` marks `warn` or `FAIL`. It exits 1 on a `FAIL` only.

| Line | Says | Cause | Fix |
| --- | --- | --- | --- |
| `ghostty` (Linux) | `not found` | Ghostty is not installed, or not on your `PATH` | install Ghostty 1.4 or newer |
| `ghostty` (Linux) | `(needs …+)` | Ghostty is older than 1.4 | update Ghostty |
| `ghostty` (Linux) | `version unreadable` | `ghostty +version` printed no version | check that `ghostty +version` runs |
| `gdbus` (Linux) | `not found` | GLib's command line tools are missing | install them (`libglib2.0-bin` on Debian and Ubuntu) |
| `Ghostty on D-Bus` (Linux) | `not owned` | Ghostty is not running, or `doctor` runs outside your desktop's session (over SSH) | start Ghostty, run `doctor` from a terminal of your desktop |
| `accessibility bus` (Linux) | `not checked: Ghostty is not on D-Bus` | see the line above | fix the line above |
| `accessibility bus` (Linux) | `Ghostty's windows unreadable` | the accessibility bus does not answer: no tab order, no automatic switch, `split` and `restore` cannot tell the active window among several | install `at-spi2-core` (there on every desktop) |
| `accessibility bus` (Linux) | `the accessibility bus's socket is gone` | another accessibility bus, started for another session bus in the same runtime directory (`dbus-run-session`, a nested desktop, a second login), took your desktop's socket path and removed the file as it stopped: no application started since can reach your desktop's accessibility bus | log out and back in |
| `panes (split)` (Linux) | ``run `cc-tty setup` once`` | Ghostty's config does not include cc-tty's pane config, through which a pane runs a command; a session started in Ghostty adds it | start a Claude session in Ghostty, or run `cc-tty setup` (`/cc-tty:doctor` offers it) |
| `pane config` (Linux) | ``holds a split's `command` `` | a split was killed midway, or one is under way: new terminals start the pane dispatcher's login shell, not your config's `command` | unless a split is under way, `cc-tty setup` empties it (a new session's start does it too) |
| `Ghostty.app` (macOS) | `not found in /Applications or ~/Applications` | Ghostty is not installed in `/Applications` or `~/Applications` | install Ghostty 1.3 or newer there |
| `Ghostty.app` (macOS) | `(AppleScript needs 1.3+)` | Ghostty is older than 1.3 | update Ghostty |
| `AppleScript` (macOS) | `Ghostty is not running: not checked` | `doctor` does not start Ghostty to ask it | start Ghostty, then run `doctor` again |
| `AppleScript` (macOS) | `no answer: allow Automation for your terminal` | macOS was not allowed to let your terminal control Ghostty, or `macos-applescript` is off | System Settings > Privacy & Security > Automation; keep `macos-applescript` enabled |
| `inside a supported terminal` | `no` | `doctor` runs outside Ghostty (another terminal, an editor's, a multiplexer that sets `TERM_PROGRAM`) | nothing, if you meant to: the band, the bell, the switches and `run_in_terminal` need sessions in Ghostty |
| `Codex hooks` | registration and trust unknown | The configuration could not be inspected or trust depends on the client | Review /hooks and start Codex with `--no-daemon`. |
| `Codex status line` | `not set by itself on this Python` | the first trusted session start selects cc-tty's status line in Codex only with Python 3.11 or later, or `tomli` | Choose **cc-tty** with `/statusline` in Codex. |
| `Codex naming` | `leaves out the conversation's name` | `tui.terminal_title` in Codex's `config.toml` has no `thread-name`: a Codex tab has its name in `cc-tty ps` and the band, not in its title | Add `thread-name` to it, or load the [`codex-shell`](cli.md#codex-shell) function. |
| `Codex hooks …` | missing, duplicate or unverified registration | Checks the enabled plugin and user hooks.json for each event | Keep one registration per event. Use unfiltered hooks. Other sources and complex regular expressions require manual review. |
| `claude` | `not found` | no `claude` on the `PATH` of the process running `doctor` | install Claude Code, or put it on your `PATH` |
| `Claude Code` | `the mod needs …+` | Claude Code is older than 2.1.332: no band, no naming, no hand-over | update Claude Code |
| `Claude Code` | `version unreadable` | `claude --version` printed no version | check that `claude --version` runs |
| `config …` | `no account` | no account is logged in in this Claude config dir | `/login` in a session on it, or remove the directory if it is left over |
| `hook records` | `none yet: is the plugin installed?` | no session started with the plugin yet | start a new session, or `/reload-plugins` in a running one |
| `idle time` | ``unknown: `auto_switch` never fires on this desktop`` | `auto_switch` is on, and the desktop cannot tell how long you have been idle (Linux without GNOME) | turn `auto_switch` off: the band works without it |
| `watcher` | `not running though` | sessions run in Ghostty but no watcher: it gave up, or was ended | `cc-tty waiting log` tells why; the next session that changes state starts it, `cc-tty waiting resume` too |
| `watcher` | `replaced once a session of this version changes state` | a watcher of an earlier plugin version still runs | nothing: a session of this version replaces it at its next change of state |
| `watcher` | `the later one stays` | the CLI you ran is older than the plugin's watcher | update the CLI (`uv tool upgrade cc-tty`) |
| `mod` | `not loaded: Claude Code …+, then` | no session in Ghostty reports its state: the mod is not loaded | update Claude Code if needed, then `/reload-plugins` in the sessions |
| `tabs` | `not checked: Ghostty's tabs cannot be read` | the accessibility bus (Linux) or AppleScript (macOS) gives no tab | see the `accessibility bus` or `AppleScript` line |
| `tabs` | `no tab order, no automatic switch` | no session's name matched a tab's title | name the sessions (`auto_name`, `/rename`); a title your shell or Ghostty's config sets hides it |
| `tabs` | `sessions share this name` | two sessions have one name: neither can be told by its tab | `/rename` one of them |
| `tabs` | `a command tab has this name too` | a session and a command tab share a name | `/rename` the session |
| `versions` | `session(s) run plugin` | sessions run another version of the plugin than the CLI you ran | `/reload-plugins` in them, or update the CLI (`uv tool upgrade cc-tty`) |
| `CLI` | `is version …, this one …` | the `cc-tty` on your `PATH` is not the plugin's version: updating one leaves the other as it was | the fix it names: `uv tool upgrade cc-tty` (or `pipx upgrade cc-tty`) for an older CLI, `claude plugin update cc-tty@cc-tty` for an older plugin |

## Error messages

What `cc-tty` (or Claude, running it) prints when it cannot do what it was asked.
`…` stands for a name, a path or a number.

| Message | Cause | Fix |
| --- | --- | --- |
| `the terminal cannot be driven here` | Linux: `ghostty` or `gdbus` not found; macOS: `osascript` or Ghostty.app not found. `open-tab`, `open-tabs` and `split` open nothing, `restore` prints the commands | install what the message names |
| ``run `cc-tty setup` once`` (Linux) | `split` needs cc-tty's pane config included in Ghostty's config, which a session started in Ghostty adds | `cc-tty setup` (or `/cc-tty:doctor`, which offers it), then split again |
| `cannot tell which Ghostty window is active: the accessibility bus does not answer` (Linux) | several Ghostty windows, and the accessibility bus does not answer | install `at-spi2-core` (there on every desktop); `doctor`'s `accessibility bus` line tells when it answers |
| `the accessibility bus's socket is gone` (Linux) | `split` or `restore` among several Ghostty windows, and the accessibility bus's socket was removed (see `doctor`'s `accessibility bus` line) | log out and back in |
| `no Ghostty window is active` (Linux) | no Ghostty window has the focus | click into a Ghostty window, then ask again |
| `Ghostty did not answer … within … s` | Ghostty, or the bus to it, is frozen or busy; on macOS, the Automation prompt may be waiting for an answer | answer the prompt; else try again, and restart Ghostty if it stays frozen |
| `macOS does not allow controlling Ghostty from here` | the Automation permission was refused | System Settings > Privacy & Security > Automation: allow your terminal to control Ghostty |
| `Ghostty's AppleScript failed: …` (macOS) | Ghostty answered with an error, quoted after the colon | check that `macos-applescript` is enabled; report it with `doctor`'s output |
| `Ghostty is not running` (macOS) | `split` found no Ghostty to split | start Ghostty |
| `another split is still under way after … s` | a split holds its lock (one at a time) and did not finish | wait for it, or close the pane it left; then try again |
| `another tab is still opening after … s` | another `open-tab` or `open-tabs` holds the lock and did not finish | select the new tab (it starts only once shown), then try again |
| `another restore is still running after … s` | a `restore` is still opening its tabs | wait for it to finish |
| `'…' did not start` | a tab whose panes were to open beside it never started its process | select the tab (Ghostty starts a tab only once it is shown); check its command |
| `no pane ran the command within … s of the split` (Linux) | Ghostty opened no pane, or a pane that did not run the pending command | close the empty pane; check `doctor`'s `panes (split)` and `pane config` lines |
| `cannot split beside '…': no terminal has this title` (macOS) | the pane to split beside has another title | name it, or split beside the tab (`--pane-beside tab`) |
| `terminals have this title` (macOS) | several terminals share the title of the pane to split beside | give the pane a name of its own |
| `cannot tell which terminal runs the session` (macOS) | the calling session's terminal has no title or directory of its own | name the session (`/rename`) |
| `no terminal found for '…'` | no tab's title shows the session's name (another title, a session outside Ghostty) | `doctor`'s `tabs` line names the sessions it cannot match |
| `'…' matches several sessions:` | the name given is shared | use one of the ids listed |
| `no running session or tab named or with id '…'` | nothing runs under that name or id | `cc-tty ps` lists the names (or ask Claude) |
| `skipped …: … no longer exists` | the session's directory was moved or deleted | resume it by hand from its new directory (`claude --resume <id>`) |
| ``cc-tty needs Python 3.9 or newer; `python3` is …`` | the `python3` on your `PATH` is older than 3.9 | install a newer Python 3 as `python3` |

Still stuck? Open an issue at https://github.com/Toilal/cc-tty/issues with
`cc-tty doctor`'s output and, for the band or the switches, the last lines of
`cc-tty waiting log`. For a security problem, follow the
[security policy](../SECURITY.md) instead.
