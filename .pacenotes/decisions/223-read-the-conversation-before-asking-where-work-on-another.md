---
issue: 223
date: 2026-12-21
paths: ["plugin/hooks/context.ts", "plugin/hooks/hand-over.ts"]
---
# Read the conversation before asking where work on another repository goes

**Why**: Only the conversation holds what the user already said, in any words or language: messages, `CLAUDE.md`, the compaction's summary. The session's model reads it all from its cache. Asked to work on its own, Claude stays here: a question would stop the run. A tab named there is still confirmed: misread, it would start another session at work.

**Ruled out**: - A list of phrases: misses other wordings. - A small model on the messages: misses `CLAUDE.md`. - Claude recording it through `hand_over`: the question returns when it forgets.
