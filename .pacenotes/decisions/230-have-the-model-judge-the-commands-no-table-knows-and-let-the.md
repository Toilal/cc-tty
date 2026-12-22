---
issue: 230
date: 2026-12-22
paths: ["plugin/hooks/bash-targets.ts", "plugin/hooks/context.ts", "plugin/src/cc_tty/bash_targets.py", "plugin/src/cc_tty/codex_guard.py"]
---
# Have the model judge the commands no table knows, and let the doubtful ones run

**Why**: No table holds every command that writes: `make`, a project's scripts, new options. The model tells, in the request that already reads the conversation. When it cannot, the command runs: questions about commands that only read would have people turn the guard off.

**Ruled out**: - Asking the model about every command: a second on each `ls`. - Counting where the program lies: most commands measured only ran a tool kept in another repository. - Remembering a verdict: the same line hardly ever comes back.
