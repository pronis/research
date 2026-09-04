# claude-office

`~/Documents/GitHub/claude-office` — a Claude Code plugin: two hooks, seven
commands, one skill. Team vault work; archived, not live.

## What it crystallized

The standing chore of a shared team vault: pull before you start, say who you
are, remember your open todos, and write down what you did at the end of every
session. Every one of those is a thing a person forgets and an agent re-derives.

The plugin is a layer inside sessions, not an app. Two shell hooks fire at the
edges of every session and are never triggered by hand:

- **session-start** pulls the vault, injects the identity and the open todos.
- **session-end** appends the session's activity to `team/<you>/activity/`, one
  file per repo.

Repos stay where they are and are never restructured — they are spokes; the vault
is the hub. `projects/*/status.md` is synthesized from the logs, so project state
is a derived artifact rather than a document someone maintains.

## Where AI re-enters

At the commands, all of them owner-invoked: `/document`, `/aggregate`, `/retro`,
`/check-in`, `/import-activity`. Synthesis and writing are the judgment; the
plumbing around them is not. The `vault-awareness` skill is the third mode — it
teaches a session that the vault exists and when to reach for it, so the owner
does not have to say so each time.

## Its self-check

`hooks/test-routing.sh` — the hooks must fire in the right sessions and stay
silent in the rest. A hook that runs everywhere is worse than no hook: it writes
noise into a shared repo. The other check is the vault itself: an activity file
that did not appear after a session means the hook did not fire, and that is
visible without asking anyone.
