---
name: context-economy
description: Keep everything an AI will later load — instructions, skills, configs, generated docs,
  briefings — as small and clear as it can be, and spend context deliberately. Use when writing a
  CLAUDE.md, a skill, a generated artifact, or when planning a large task. Not for prose humans read
  (use writing-clearly-and-concisely).
tags:
- context
- instructions
- tokens
metadata:
  source: derived from the owner's standing rules — clarity only, reasoning lives elsewhere
---

# Context economy

A system that generates long instruction lists has defeated the small-model
premise it exists to serve. Every generated artifact carries a budget.

## Writing for a context window

- **Clarity only, never reasoning.** Why a rule exists, what it replaced, the
  incident behind it: that goes in the commit message, the ADR, the wiki page, the
  memory note. The instruction file gets the instruction.
- **One rule per bullet, two lines maximum** — the rule, and the fact needed to
  apply it. A bullet that reads as a story gets cut to its instruction.
- **Thin manual, deep references.** The entry file says when and what; the detail
  sits in files loaded only when needed.
- **A knob is a cost.** A feature adding a file, a flag or a concept the owner must
  learn is wrong unless it removes one.

## Spending a window

- Past ~100k tokens quality degrades. Break a large task into related chunks and
  compact between them.
- A subagent starts cold and re-derives context, so it is the expensive path: use
  one only when the reading is large and the answer is small.
- Load one skill for one task. Continuity belongs in the knowledge base and the
  audit trail, never in a window kept open.

## Self-check

Delete every sentence that explains *why*. If the artifact still tells the reader
exactly what to do, the cut was right — and it is now the version to ship.
