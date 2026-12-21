---
issue: 215
date: 2026-12-21
paths: ["plugin/src/cc_tty/codex_tabs.py"]
---
# Name a Codex conversation only where the tab's title shows the name

**Why**: Codex titles by itself a conversation without a name, after its first prompt, and lists it under that title in `codex resume`. Naming it `api2` costs that title, so it is worth it only where the tab shows the name.

**Ruled out**: - Naming every conversation: with a title that leaves the name out, the automatic title is lost and nothing is gained. - Naming none: with the default title, the tab would never show the name cc-tty lists it under.
