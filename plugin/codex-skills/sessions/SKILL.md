---
name: sessions
description: List or focus Claude and Codex sessions in Ghostty, or visit the next waiting session.
---

Run the bundled CLI relative to this SKILL.md, from the user's directory.
Use `python3 <skill-directory>/../../scripts/cc-tty ps --json` to list sessions.
Only select entries whose `kind` is `claude` or `codex`. Skip command tabs.
Identify the requested tab by project, name or ID. Ask which one if ambiguous.
For a switch, run the same CLI with `focus-id SESSION_ID PID`, using the full
`session_id` and `pid` from the selected entry. Names may be missing or shared.
Use `next` to visit the next waiting session.
If the selection has changed or is ambiguous, refresh the list and ask again.
