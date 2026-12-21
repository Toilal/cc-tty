---
name: restore
description: "Reopen Claude and Codex sessions and terminal tabs after a crash, a reboot or a night: 'my computer crashed', 'restore my sessions', 'bring back my tabs', 'where was I', 'reopen the tab I just closed'."
argument-hint: "[SESSION...] [--repo PATH] [--all] [--since HOURS] [--summary | --no-summary] [--account TEXT] [--scan | --closed] [--target new-window|current-window]"
allowed-tools: ["Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/cc-tty list)", "Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/cc-tty list --all)", "Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/cc-tty list --since 72 --all)", "Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/cc-tty list --scan)", "Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/cc-tty list --closed)", "Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/cc-tty list --closed --all)", "Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/cc-tty list --since 168)"]
---

# Restore interrupted sessions

The CLI is `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/cc-tty` (written `cc-tty` below).

1. List what would come back (`--target` is `restore`'s alone: leave it out here):

   ```
   cc-tty list $ARGUMENTS
   ```

   It shows the last batch: the sessions and tabs interrupted together, i.e. what one
   crash took down (Claude and Codex sessions, and the command tabs cc-tty opened, such
   as dev servers). A tab or window the user closed is not interrupted: when they ask to
   reopen what they closed, add `--closed` (the last tab or window closed, or
   session left with `/exit`; with `--all`, every one of the last 24 hours).

   When the user names sessions or a project, choose them: their names (or ids)
   right after `list`, written together (`cc-tty list api web --since 72`, never
   `list api --since 72 web`), or `--repo PATH` for a project's sessions (its last
   batch; with `--all`, every one of the window). A named session is looked for in
   the whole `--since` window, not only the last batch. A name that matches nothing
   exits 1 with one line saying so: look further back with `--since`, or try
   `--closed` or `--scan`.

   When the user picks up their work the next morning or after a weekend, add
   `--since 168`: the last batch of the past week, the evening the terminal was quit or
   the computer shut down.

   Each session comes with where it stopped (`last active`, the last prompt
   `asked`, Claude's last text `replied`) when even the latest one stopped working
   over an hour ago, i.e. the user comes back to their work rather than after a crash.
   A session of another Claude account comes with its `last active` only.
   `--summary` or `--no-summary` forces it either way, when the user asks.

2. If the list is empty, retry with `--all` (every interrupted session of the last 24
   hours; not with names, which already look through the whole window), `--since 72
   --all` (further back), then `--scan` (sessions started before cc-tty was
   installed, found from their transcripts), then `--closed --all`: when
   the terminal kept running, what went away was closed, not crashed (a closed window looks
   like a crash to the user). With `--closed`, an empty list sends you the other way:
   sessions started before cc-tty recorded their terminal count as interrupted, so
   retry without it. Say which one found them.

3. Show the list in a short table (time, name or title, directory); with the
   summaries, add a column saying in a few words where each session stopped and what
   was next, from `asked` and `replied`. When the user
   asked to bring everything back, go on; otherwise ask before reopening.

4. Reopen them, with the same options as the list that found them:

   ```
   cc-tty restore $ARGUMENTS
   ```

   Each comes back in its window, in its tab's place, resumed where it stopped (same
   conversation, directory and Claude account). Their windows are new ones, except
   when this session's window holds no other tab (one opened after a reboot to ask
   for the restore): that window takes the first window's tabs. `--target
   current-window` puts them all in the current window, `--target new-window` all in
   new windows: pass one only when the user asks.

5. Report in one line how many came back and where, as the command prints it.
   Sessions whose directory is gone, and Codex tabs whose conversation cannot be
   resumed, are skipped (the command says so): mention them.

## Without asking

Claude Code runs these `list` lines without asking, written exactly so (these options,
in this order, nothing added):

```
cc-tty list
cc-tty list --all
cc-tty list --since 72 --all
cc-tty list --scan
cc-tty list --closed
cc-tty list --closed --all
cc-tty list --since 168
```

Any other `list` line (a name, `--repo`, `--account`, another `--since`) meets its
permission prompt, as every `restore` does.
