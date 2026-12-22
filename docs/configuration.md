# Configuration

## Plugin options

| Option | Values (default first) | Effect |
| --- | --- | --- |
| `band` | `hint`, `above`, `switches` | where [the band](band.md) of your sessions shows: at the right end of the line under the prompt, keys only (`hint`); on a line of its own above the prompt, with buttons to click (`above`); above the prompt only around automatic switches (`switches`) |
| `keyboard` | `ctrl-arrow`, `shift-arrow`, `alt-arrow`, `pad`, `ctrl-pad`, `shift-pad`, `alt-pad` | the keys that walk the band: the arrows with Ctrl, Shift or Alt, or the keypad's digits, alone or with a modifier ([every key](band.md)) |
| `order` | `tabs`, `waiting`, `oldest`, `newest` | the band's order: as the terminal's tabs, the sessions waiting for you first, or by start |
| `auto_switch` | `off`, `questions`, `all` | once you are idle, take you to the sessions waiting for you: none, questions and permissions only, or finished turns too ([details](band.md#taken-to-them-once-you-are-idle)) |
| `auto_switch_delay` | `3` (seconds, 1 at least) | how long you must be idle before `auto_switch` starts its 5-second countdown |
| `classify_answers` | `true`, `false` | as a turn ends (after `classify_answers_delay`), a small model (haiku, on the session's account) reads the end of its answer: one that asks you something in prose, waits on your decision or hands you a step to take waits for you as a question does ([details](how-it-works.md#sessions-waiting-for-you)) |
| `classify_answers_delay` | `0` (seconds) | how long a session stays idle after a turn before `classify_answers` reads its answer: at once by default; with more, a turn you answer sooner is never read |
| `notify` | `all`, `questions`, `off` | what rings a session's tab: a question, a permission or a finished turn; questions and permissions only; nothing |
| `hand_over` | `ask`, `terminal`, `here` | when Claude is about to change another repository, or you ask for work there: ask whether to send it to a tab open on it, a new tab, or keep working here, unless the conversation already says it, a command cc-tty does not know being judged by the session's model; ask only in sessions running in a supported terminal (Ghostty); never ask. Codex sessions follow it too ([details](how-it-works.md#handing-work-over-to-another-repository)) |
| `parent_in_name` | `false`, `true` | name the new Claude tab a hand-over opens on another repository after the session handing the task over, then the repository (`web > api`), rather than after the repository alone (`api`) ([details](how-it-works.md#handing-work-over-to-another-repository)) |
| `auto_name` | `true`, `false` | name each new session you start after its repository ([details](how-it-works.md#naming-sessions)) |
| `run_commands` | `ask`, `here`, `pane-right`, `pane-down`, `pane-left`, `pane-up`, `tab` | where a command Claude starts that keeps running or needs you runs: ask each time, in the session as without the plugin, or without asking in a pane on that side or a new tab |
| `run_commands_also` | `[]` (a list of commands) | commands `run_commands` handles beside those cc-tty knows, each by its first words: `just serve` covers `just serve --port 3`, not `just serve-docs` ([details](how-it-works.md#commands-to-watch-or-answer)) |
| `run_commands_never` | `[]` (a list of commands) | commands Claude always runs in its session, each by its first words (`ssh`); they win over `run_commands_also` |
| `same_account` | `false`, `true` | the Claude sessions and commands cc-tty opens start on the account of the session opening them, rather than on the one a new terminal would pick in their directory ([details](how-it-works.md#account-of-new-sessions)) |

Set them in Claude Code with `/plugin configure cc-tty@cc-tty`, or in `/plugin`:
**Installed**, the plugin, **Configure options**. From a shell:

```sh
claude plugin configure cc-tty@cc-tty          # the options and their values
echo '{"auto_switch": "all", "band": "above"}' \
  | claude plugin configure cc-tty@cc-tty --values-stdin
```

Options left out keep their values. `--values-stdin` reads strings only: set the list
options (`run_commands_also`, `run_commands_never`) in `/plugin configure`. The mod reads the options as it loads: a session
started afterwards gets them, a running one after `/reload-plugins`. `same_account`
is read by the hooks, which record it with the session: in a running session, it
applies after the next turn.

Codex has no options of its own: the bell of a Codex tab follows `notify`, and the
switches to and from it `auto_switch` and `auto_switch_delay`, as the last Claude
session to start or change state had them. As long as the Claude plugin has never run
on the machine, they have their defaults: every tab rings, no automatic switch.

## Environment variables

| Variable | Effect |
| --- | --- |
| `CC_TTY_CONFIG_DIRS` | more Claude config dirs to look into, besides `~/.claude`, the current `CLAUDE_CONFIG_DIR` and claude-switch's accounts (`:` between them) |
| `CC_TTY_AUTO_NAME` | `0`: do not name new sessions after their repository, as `auto_name` off |
| `CC_TTY_SAME_ACCOUNT` | `1` or `0`: overrides `same_account`, also for cc-tty run outside Claude |

Set by cc-tty for the processes it starts, not meant to be set by hand:

| Variable | Use |
| --- | --- |
| `CC_TTY_CLIENT` | random launch identity set by `cc-tty codex` on its interactive client |
| `CC_TTY_CODEX_SHELL` | marks a shell where the optional Codex function was loaded for doctor |
| `CC_TTY_RUN_ID` | the record of a tab or pane cc-tty opened, for its [launcher](how-it-works.md#tabs-cc-tty-opens); the mod leaves the session there unnamed |
| `CC_TTY_HANDED_OVER_BY` | the session that handed over the task a new tab was opened for: the one its reports go to |
| `CC_TTY_COMMAND` | a tab's command line, handed to `/bin/sh` by a login shell that is not sh-like (fish…), and unset before the command runs |
| `CC_TTY_PANE` | the script a new pane runs, handed to `/bin/sh` the same way on Linux |
| `CC_TTY_HISTORY` | the command a stopped tab's shell puts in its history |
| `CC_TTY_TITLE` | the name a stopped tab's shell keeps in the tab's title (bash, zsh, fish) |
| `CC_TTY_ZDOTDIR` | the user's `ZDOTDIR`, kept while that shell (zsh) loads cc-tty's rc files |

## State directory

cc-tty keeps its records (sessions, tabs, layouts, session states, the watcher's
log) and the files it hands the terminal in one directory:

- `$XDG_STATE_HOME/cc-tty` when `XDG_STATE_HOME` is set;
- else, on Linux, `~/.local/state/cc-tty`;
- else, on macOS, `~/Library/Application Support/cc-tty`.

`cc-tty waiting where` prints its `waiting/` subdirectory. Records are deleted
14 days after their session or tab ended, and only the last 50 layout snapshots are
kept.

The directory and those under it are private (`0700`), and so are its files (`0600`;
`0700` for the scripts it hands the terminal), whatever the umask. Each file is written
whole, through a temporary file beside it, under its directory's lock (`.lock`). A
record that cannot be read counts as absent, and a line in `rejected.log` names it,
once per version of the file.
