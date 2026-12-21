---
name: tab
description: Open a new Ghostty tab running Codex in a project.
---

Resolve the requested project from the user's directory. Ask if ambiguous.
Run `python3 <skill-directory>/../../scripts/cc-tty open-tab --agent codex DIRECTORY`
using this SKILL.md's directory and an absolute project path. Default to the user's
working directory. Run the command from the original working directory so
cc-tty can identify the calling Ghostty window. Quote paths and pass an initial
task only when requested, as one literal argument to `--prompt`. Report the
resulting tab or error.
