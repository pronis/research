---
entry: skill:verify-before-claim
load_bearing: 4
install: "cp -r seed/skills/verify-before-claim ~/.claude/skills/verify-before-claim"
undo: "rm -rf ~/.claude/skills/verify-before-claim"
---

An agent reporting a prediction as a result is the failure that costs the most to undo, because the wrong fact is re-read as settled every session after.
