---
entry: skill:context-economy
load_bearing: 3
install: "cp -r seed/skills/context-economy ~/.claude/skills/context-economy"
undo: "rm -rf ~/.claude/skills/context-economy"
---

Quality degrades past a full context window. This is the skill that decides what
not to load, which is most of what makes long tasks finish.
