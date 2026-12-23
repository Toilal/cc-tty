# cc-tty

**Your Claude Code sessions, at home in your terminal.**

You run a dozen Claude Code sessions in your terminal, one per tab, one per repository, all
at work at once. This plugin lists them all under your prompt, a dot each in its
state's color, and takes you to the one that needs you in one key. Each session stays
on its own repository, tabs and dev servers open from one prompt, and when the
terminal crashes, they all come back.

[Ghostty](https://ghostty.org) is the reference terminal, and today the only one
supported, on Linux and macOS: the terminal is driven through one backend per terminal
and platform, open to others. *An unofficial plugin, not affiliated with the Ghostty
project.* The plugin runs inside Claude Code. It can also open a new Codex CLI tab.

Install it from Claude Code:

```
/plugin install cc-tty --marketplace Toilal/cc-tty
```

The features, the demo and the other install steps are on the
[website](https://toilal.github.io/cc-tty/) and in the
[project's README](https://github.com/Toilal/cc-tty/blob/main/README.md).

## Try it

Once a second Claude session is open in the terminal, the band of your sessions shows
under the prompt: Ctrl+← and Ctrl+→ take you to the session before or after, Ctrl+↑
to the ones asking you something. Then ask Claude, in plain words:

- *"open api and web in new tabs"*: a tab per project, each running a new Claude
  session named after it;
- *"run the dev server in a pane on the right"*: a pane beside this session, where you
  watch the server while Claude goes on;
- *"fix the login form in ../web"*: Claude asks whether to hand the work over to the
  Claude or Codex tab open on that repository, a new one of either, or keep it here;
- *"which session is waiting for me?"*, *"go to the api tab"*;
- *"my computer crashed, restore my sessions"*: every interrupted session reopened in
  its window and tab order, each on its own account.

## Requirements

Claude Code 2.1.332+, Python 3.9+ as `python3` (standard library only), and Ghostty:
1.4+ (GTK) with `gdbus` on Linux, 1.3+ on macOS. Run `/cc-tty:doctor` once after
installing: it checks your setup and, on Linux, offers the one-line Ghostty config
panes need. Options are set with `/plugin configure`:
[every option](https://github.com/Toilal/cc-tty/blob/main/docs/configuration.md).

## What it runs, reads and stores

cc-tty makes no network request of its own. The Claude or Codex session you choose handles the task as a prompt and may send it to its configured provider. With `classify_answers` on (the default), it asks Claude Code for one small model call (haiku) as each turn ends: the end of that turn's answer goes, through the session's own Claude Code client and account, to the model provider that wrote it, nowhere else. Before it asks where work on another repository goes (`hand_over`), it has the session's own model read the conversation, by the same way, to tell whether you already said it. A shell command that concerns another repository and that cc-tty does not know is given to that model too, in the same request, to tell whether it changes that repository. In a Codex session, that reading is one ephemeral `codex exec` request, on your Codex account and the session's model.

- **Hooks.** `SessionStart`, `Stop` and `SessionEnd` run
  `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/cc-tty hook …`, which records the session
  (id, directory, `CLAUDE_CONFIG_DIR`, Claude's pid, Ghostty tab) and how it ended. When
  the watcher does not run, the first two also start a background snapshot of
  Ghostty's windows and tab titles: at most every 3 seconds as a session starts,
  every 20 seconds after a turn. In a session started in Ghostty, `SessionStart`
  also runs `cc-tty setup` (on Linux, the include line below). The Codex plugin's
  `PreToolUse` hook runs the same script before each of Codex's tool calls, and
  refuses a shell command or a patch that changes another repository than the
  session's until you said where that work goes: the refusal's reason has Codex ask
  you (Codex lets a hook neither ask nor open a dialog). A hook never fails a
  session: errors are swallowed.
- **The mod** (`hooks/register.ts` and the modules it imports, loaded by
  `hooks/hooks.json`):
  - names each new session you start yourself after its repository, by running
    `/rename` (resumed and restored sessions keep theirs), whose answer it does not
    draw in the conversation;
  - adds three tools, `hand_over`, `report_back` (a handed-over task's progress,
    questions and end, sent back to the session that handed it over) and
    `run_in_terminal`, whose descriptions tell Claude when to use them;
  - asks you before Edit, Write, NotebookEdit or Bash changes another repository
    (reading one is not asked about; a courtesy, not a security boundary: a command
    can write elsewhere unseen, through a script or `eval`), and
    before Bash runs a command that keeps running or needs you (a dev server, a
    login); a failure of its own lets the tool call through, but a new tab you chose
    that then fails to open refuses it; its questions go through `AskUserQuestion`,
    to which it adds the descriptions of its own choices, and to no other question;
  - before asking about another repository, has the session's own model read the
    conversation (`$.model.fork`: the session's last request again, its conversation
    and instructions, with one question after it, on the session's own account), and
    asks nothing when you already said to do the work here. A Bash command cc-tty does
    not know, run in another repository or given a path there, goes with that question
    (its first and last 4,000 characters), for the model to tell whether it changes
    that repository: nothing is asked when it does not. Said of every repository,
    the answer is kept in memory until you write again; said of one, it is stored as
    "Keep working here" is (see below);
  - has a command bound for a pane or a tab meet what the same command run with Bash
    meets: your permission rules and mode, and the `PreToolUse` hooks set on `Bash`;
    it reads Claude Code's `sandbox` setting, since a pane or a tab runs outside the
    sandbox: in a sandboxed session the `Bash` guard stays out of the way and
    `run_in_terminal` asks unless one of your permission rules allows the command;
  - records whether the session works, waits for an answer or finished its turn, as
    Claude Code tells it, ringing the tab's bell (the BEL character written to its
    terminal) when it starts waiting;
  - with `classify_answers` on (the default), as a turn ends (or once the session
    has stayed idle `classify_answers_delay` seconds after it), sends the end of that turn's
    answer (its last 6,000 characters) through `$.model.complete` to haiku, on the
    session's own account, and records the session as waiting for you when the
    answer leaves something to you;
  - shows the band of the sessions under the prompt (or above it, `band` at `above`);
  - keeps your last prompt in memory, to hand it over to the Claude session you pick
    (`$.session.send`, local; to a session of another Claude account, through that
    session's socket in `$XDG_RUNTIME_DIR/cc-socks/`); a task handed to a new Claude or Codex tab is
    that tab's first prompt, written to its record (see below), and one handed to an open
    Codex tab goes to Codex's daemon, over its local socket, as that conversation's
    next turn;
  - tells whether the prompt box holds a draft, to call off an automatic switch and
    let the keypad's digits type: from the box's edits, and one read of the box as
    the mod loads, without keeping what it says;
  - writes the time of your last keystroke in the prompt box to its state directory,
    which the watcher counts as input, as it does any key; a plugin loaded from a
    checkout (a development install, not one from a marketplace) runs
    `/reload-plugins` in each session when you run `cc-tty waiting reload`;
  - runs `scripts/cc-tty` for the machine work (finding sessions, opening tabs, panes).
- **The watcher** (`cc-tty watch`, one per machine) runs in the background while
  sessions are open in Ghostty: it starts as one of either agent starts or changes state
  there, and stops once none is left. It rings the tab of a Codex whose turn ended or
  whose approval stays pending, as the `notify` option says. A watcher of an earlier version is asked to step down for
  the new one, and stopped (`SIGTERM`) when it predates that request. When a session
  or a tab ends on a signal, a short-lived background `cc-tty settle` records, a
  few seconds later, whether Ghostty closed it. As a session starts or a turn ends, at
  most once a minute, a background `cc-tty tidy` records how those no hook saw end did
  and deletes the records too old to restore.
- **What it reads:** the focused Ghostty window's title, read by the watcher every
  second (every 5 seconds on macOS while no session waits for you), and the titles of
  Ghostty's windows and tabs for the layout snapshots: on Linux from the
  accessibility tree, over a local connection to the D-Bus session and accessibility
  buses, asking Ghostty alone; how long you have been idle (GNOME's idle monitor,
  IOKit on macOS), only while `auto_switch` is on, a switch is announced or a question
  is being answered; Claude Code's live sessions (`<config dir>/sessions/*.json`), the
  transcripts of the sessions it lists or restores (titles, and the last prompt and
  reply for "where you stopped"), the account email in `.claude.json`, and the
  process table (`/proc` on Linux, `ps` on macOS, command lines included), from which
  it reads, of Claude processes and of an earlier watcher, only a few variables of
  their environment: `GHOSTTY_SURFACE_ID` (their Ghostty tab), `TERM_PROGRAM`,
  `CC_TTY_RUN_ID`, `CC_TTY_HANDED_OVER_BY`, `HOME` and `XDG_STATE_HOME`; of your
  interactive Codex processes, the first three, `CC_TTY_CLIENT` and `CODEX_HOME`,
  their working directory and start time. For those, it also reads the names of your
  Codex conversations (`session_index.jsonl`) and asks Codex's shared daemon, over
  its local socket, which conversations it runs: their directory, creation time and
  name, and whether a turn is at work in them or waits for you. `restore` looks for the
  file of each Codex conversation it reopens, by its name under `$CODEX_HOME/sessions`,
  and reads its first line. Before a Codex session changes another repository, the
  `PreToolUse` hook reads that conversation's file (`transcript_path`): its first line,
  and your messages and `AGENTS.md` instructions, its last 40,000 characters of them
  sent to the reading below, with the shell command to judge when cc-tty does not know
  it.
  When Claude lists interrupted sessions for you, it is shown a short excerpt of each
  one's last prompt and reply, for the sessions of its own Claude account only: of
  your other accounts' sessions, it sees when they were last active, not what they
  said.
- **What it stores:** session, tab, layout and session state records in its state
  directory: `~/.local/state/cc-tty/` on Linux, `~/Library/Application
  Support/cc-tty/` on macOS, `$XDG_STATE_HOME/cc-tty/` when that is set.
  The name given to each Codex tab is kept with its process, until it ends. A record of
  each Codex tab is kept too, for `restore`: its name, directory, Codex home,
  conversation id and the path of its file, process and terminal, and whether it runs
  on Codex's shared daemon. The Codex plugin's hooks add the state of each conversation
  (thread and turn IDs, dates, the daemon's process), and the last values of `notify`,
  `auto_switch`, `auto_switch_delay` and `hand_over` are kept for the Codex tabs. For
  each Codex conversation that met another repository (`codex-guard.json`, dropped 14
  days after it was last used): the paths of the repositories kept here (each with
  when it was last touched), sent to a tab or asked about, the choice for every
  repository, and the last answer the reading gave for each, with how many messages
  you had written then.
  With each conversation, in Claude Code's own store for plugins (`$.state`): the paths
  of the repositories you kept in the session (each with when it was last touched), the
  choice for every repository, the paths of those you sent to a tab, and the ids of the
  sessions it exchanged tasks or reports with.
  A session's record also keeps the plugin's options, its version and the path of
  the transcript. A tab's record holds the command the tab runs, and the first prompt
  of a Claude tab or a Codex tab, including a task handed over. Claude's prompt is
  cleared when the session takes it. The launcher clears the Codex prompt before
  starting Codex. If the launcher never starts, the record can retain the prompt
  until cleanup. Other users of the machine may see prompts in the command lines
  of `cc-tty`, `claude` or `codex` with `ps`. The watcher keeps a log of its last 200 decisions
  (`events.log`), and files it could not read are noted in `rejected.log`. Records
  are deleted 14 days after their session or tab ended, and only the last 50 layout
  snapshots are kept. Python writes its bytecode cache (`__pycache__`) into the
  plugin's folder.
- **What it changes in Codex:** when Codex's terminal title shows the conversation's
  name, a conversation without one gets its tab's name through the daemon, once tied
  to the tab. Codex then gives it no title of its own. The first trusted session
  start of the Codex plugin adds cc-tty's `status_line_provider` to `config.toml`
  when none is set, once.
- **What it runs:** `ghostty` and `gdbus` on Linux, and `bash` on a script it writes
  to its state directory, run as a new window's first tab to open the others;
  `osascript`, `ioreg` (idle time), `ps` and `sysctl` (boot time) on macOS; `claude`
  to start or resume Claude sessions, `codex --no-daemon` for a new Codex tab
  (with Node for npm installations), `codex app-server daemon start` for a tab of
  the shared daemon opened by `cc-tty codex`, `restore` or the `codex-shell` function,
  `codex exec --ephemeral --ignore-user-config --disable hooks --disable plugins
  --disable memories -s read-only` in an empty folder of its state directory for a
  Codex session's reading of its conversation (no tool, hook or plugin runs, no
  conversation is kept; stopped after 15 seconds), and shell commands through your
  login shell (`$SHELL -l`). Once a command tab's command ends, its shell starts with
  rc files cc-tty writes to its state directory (bash `--rcfile`, zsh `ZDOTDIR`),
  which load yours, put the command in the history and keep the tab's title (`■
  <name>`, `▶` while a command runs) over your prompt's, with a `DEBUG` trap in bash
  when you have none; fish gets the same title through `fish -C`. `doctor` also runs
  `ghostty +version`, `claude --version`, your login shell (`$SHELL -lc 'command -v
  claude'`, which runs its startup files) and a `gdbus` call checking that Ghostty
  owns its D-Bus name; on macOS, `defaults`, `pgrep` and an `osascript` asking
  Ghostty's version, which may raise macOS's Automation prompt. To find the account a new Claude
  tab starts on (unless `same_account` is on), it runs `direnv exec <dir>` when
  direnv is installed and, when that sets nothing, your `$SHELL -i` in the
  directory, detached from your terminal: the directory's `.envrc` (as direnv allows it) and your shell's
  startup files run.
- **What it stops:** only when you ask to close a session or a command tab
  (`cc-tty close`, the `sessions` skill): `SIGTERM` to its Claude process (for a
  command tab, its launcher) and, to
  close its tab on Linux, `SIGHUP` to the other processes of that tab, as closing the
  tab yourself would.
- **What it changes:** nothing in Claude Code's settings or permission rules. While
  one of its skills is active, Claude runs without asking a few cc-tty commands
  that open or close no tab or pane (listing sessions, bringing a tab to the front,
  pausing the automatic switches, `doctor`), [listed
  here](https://github.com/Toilal/cc-tty/blob/main/docs/how-it-works.md#commands-claude-runs-without-asking);
  every other one meets Claude Code's permission prompt.
  On Linux, a session starting in Ghostty runs `cc-tty setup`, which adds one
  `config-file` include line to Ghostty's config (once), so panes can run a
  command.

No data is collected: the
[privacy policy](https://toilal.github.io/cc-tty/docs/privacy.html) says it in
plain words. Found a security problem? Report it privately, as the
[security policy](https://github.com/Toilal/cc-tty/blob/main/SECURITY.md) says.

## License

[MIT](https://github.com/Toilal/cc-tty/blob/main/LICENSE)
