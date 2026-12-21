---
name: sessions
description: List, focus or close Claude and Codex sessions and command tabs in Ghostty, or visit the next waiting session.
---

Run the bundled CLI relative to this SKILL.md, from the user's directory:
`python3 <skill-directory>/../../scripts/cc-tty`, written `cc-tty` below.

`cc-tty ps --json` lists every tab: `kind` is `claude`, `codex` or `command`.
Identify the requested one by project, name or ID, whichever agent runs in it.
Ask which one if ambiguous.

- To switch to a session, run `cc-tty focus-id SESSION_ID PID`, with the full
  `session_id` and `pid` of the selected entry: names may be missing or shared.
  For a command tab, run `cc-tty focus SESSION_ID`.
- To visit the next waiting session, run `cc-tty next`.
- To close a tab, run `cc-tty close SESSION_ID`, with the full `session_id`; add
  `--keep-shell` to stop what runs in it and keep its shell. Confirm before closing
  unless the user named exactly what to close. Pass on the line it prints: a turn at
  work in a Codex tab can go on in Codex's daemon. It refuses to close the tab this
  conversation runs in.

If the selection has changed or is ambiguous, refresh the list and ask again.
