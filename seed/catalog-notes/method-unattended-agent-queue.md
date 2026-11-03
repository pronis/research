---
kind: method
name: unattended-agent-queue
load_bearing: 5
install: "keep a queue file of one-line tasks, each naming its repo and its check; run them one at a time with a gate that reverts a failing commit"
undo: "stop running the queue; every task already landed as its own commit"
detect: [conductor]
---

Agent time is only useful unattended if a failed task cannot leave the tree worse than it found it. A per-repo check that reverts the commit is what makes an unwatched run safe to start.
