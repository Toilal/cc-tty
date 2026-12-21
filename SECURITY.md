# Security policy

## Supported versions

Only the latest release gets fixes: the version on `main`, on
[PyPI](https://pypi.org/project/cc-tty/) and in the plugin marketplace. A fix comes
in a new release; plugin users get it with `claude plugin update cc-tty@cc-tty`,
CLI users with `uv tool upgrade cc-tty` (or `pipx upgrade cc-tty`).

## Reporting a vulnerability

Do not open a public issue. Report it privately through GitHub's private vulnerability
reporting: the **Report a vulnerability** button of the repository's
[Security tab](https://github.com/Toilal/cc-tty/security), or directly
https://github.com/Toilal/cc-tty/security/advisories/new.

Include:

- the version (`cc-tty --version`, or the `versions` line of `cc-tty doctor`),
  the platform, the terminal and its version, and the Claude Code version;
- what an attacker controls (a file in a repository, a session's name, a tab's title,
  a transcript, another local user…) and what they get;
- the steps to reproduce it, with neutral paths and names (`/work/api`).

`cc-tty doctor` masks your home directory and emails by default, so its output can
be pasted as is.

The report and its discussion stay private in the advisory until a fix is released;
the advisory is then published with the release.

## Scope

cc-tty runs on your machine, as you. It makes no network request of its own: it talks to
the terminal (Ghostty through its CLI, D-Bus or AppleScript), to the desktop over the session bus's
local socket, and to Claude Code through its files and the plugin API. Through that API, with
`classify_answers` on, it has Claude Code send the end of an answer left idle to the session's own
model provider (`$.model.complete`, haiku), on the session's account. Before it asks where work
on another repository goes (unless `hand_over` is `here`), it has the session's own model read the
whole conversation (`$.model.fork`), sent where the session's requests go, on the same account.
In a Codex session, the Codex plugin's hook sends your messages and `AGENTS.md`
instructions in that conversation to one ephemeral `codex exec` request, on your Codex
account, with no tool, hook or plugin.

### Trust boundaries

- **Permissions stay Claude Code's.** The plugin adds no permission rule and changes
  no setting. A command `run_in_terminal` starts in a pane or a tab meets Claude Code's
  verdict on the same command run with Bash (on `cd '<directory>' && <command>` when it
  is given another directory) and the `PreToolUse` hooks set on `Bash`. A question the
  mod asks, answered with text of your own instead of a choice, refuses the tool call.
- **The skills pre-approve exact command lines** (listed in
  [how it works](https://github.com/Toilal/cc-tty/blob/main/docs/how-it-works.md#commands-claude-runs-without-asking)),
  none of which opens or closes a tab or a pane, or runs a command in one.
- **The cross-repository guard is a courtesy, not a boundary**: it reads a Bash
  command line's text and does not see what the text does not say. A command it misses
  is a bug, not a vulnerability, unless it leads to one of the cases in scope below.
- **`report_back` delivers only to a session that handed this one a task**: one named
  by a task message the plugin itself sent, or the one a new tab was opened for. The
  plugin's name on a message is the sending session's claim: this keeps one user's
  sessions from reporting to the wrong one, not another program of the same user.
- **The state directory is private**: directories `0700`, files `0600` (scripts
  `0700`), whatever the umask. An id read from a record or given on the command line is
  checked (letters, digits, `-`, `_`) before it names a file.
- **What runs in a tab** is the command cc-tty was asked for, through your login
  shell. To find the account a new Claude tab starts on, it runs
  `direnv exec <directory>` (direnv applies its own allow list) and your `$SHELL -i` in
  that directory, which loads its startup files.

### In scope

- Anything a repository's files, a session's name, a tab's title, a transcript or a
  message from another session can do to make cc-tty run a command, open a tab or a
  pane, or hand work over, without your answer.
- A way for `run_in_terminal`, the `Bash` guard or a skill's pre-approval to start a
  command that Claude Code would have asked about or refused for the same command run
  with Bash.
- `report_back` delivering to a session that handed over no task.
- State files another user can read or write, or a path built from a record or an
  argument that leaves the state directory.
- Data that leaves the machine, or the personal data that `doctor` and `waiting log`
  say they mask showing in their default output.

### Out of scope

- What another program running as your user can do: it can already read and write the
  state directory, drive the terminal and run commands.
- Commands you, your permission rules or your hooks allowed.
- Vulnerabilities in Claude Code, Ghostty, direnv or your shell: report them to their
  projects.
