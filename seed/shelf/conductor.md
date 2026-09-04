# conductor

`~/Documents/GitHub/conductor/conductor.py` — one file, ~1100 lines, stdlib only.

## What it crystallized

Running an agent on a task, over and over, by hand: open a session, paste the
instruction, watch, check the result, commit, next. The pathway that replaced it:
watch one Obsidian note for unchecked `- [ ]` task lines, run each through Claude
Code in a separate config home, and record what happened.

Everything that used to be a judgment made per run is now a mechanism:

- **The queue is a note.** Tasks are edited in Obsidian or one line of `sed` —
  the surface the owner already uses. `- [/]` parks a line; the runner skips it.
- **The brake is in the note too**, read live from its header while a task runs:
  `STOP` holds the queue and kills the run, `ABORT` kills one task and moves on.
- **A separate config home** (`~/.claude-conductor`) — its own minimal global
  instructions, credentials symlinked, none of the interactive session's plugins,
  hooks, MCP servers or memory. Measured 24.9k first-turn tokens against 48k.
  It also keeps unattended tasks away from stateful tools whose state is global.
- **Evidence is a commit.** HEAD before and after; work left uncommitted is
  recorded as failure however well it went, and a dirty tree skips the next task
  in that repo.
- **A timeout is a cost, not a safety.** 30 minutes killed a task that had done
  the work and not yet committed, leaving the repo dirty and skipping the rest of
  the queue. One hour, against a slowest-ever 11 minutes.

## Where AI re-enters

Inside the task, and nowhere else: the runner never judges the work. It also
never decides a task needs no change — the agent's own `NO CHANGE NEEDED` opener
is what distinguishes a false premise from a job left undone, and only the agent
can tell them apart.

## Its self-check

`.conductor-check` — an executable each repo drops at its own root, because only
the repo knows its definition of done. It runs after the task's commit, and a
non-zero exit reverts the commit. The agent runs it itself before finishing.
