---
entry: skill:load-state-before-acting
load_bearing: 4
install: "cp -r seed/skills/load-state-before-acting ~/.claude/skills/load-state-before-acting"
undo: "rm -rf ~/.claude/skills/load-state-before-acting"
---

Disk and live output beat memory. A remembered file is a stale snapshot, and acting on one is how two sessions quietly overwrite each other.
