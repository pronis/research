---
name: writing-code
description: Use for any code work — writing, adding, refactoring, fixing, reviewing, or documenting code.
  Routes to the right process skill for each phase, sets the documentation standard, defines when a change
  is actually done, and governs subagent and context spending.
metadata:
  curated:
    when_to_use: implement, add a feature, fix a bug, refactor, write tests, build, debug, review a diff,
      write docs or a README, set up a new project, "why is this failing", "make it work"
---

# Code work

Read `references/documentation.md` before writing any documentation, README, or
docstring. Do not write docs from memory — the four-quadrant rules are specific.

## The loop

Per feature, in order. Each phase has a skill that owns it — use it, don't
improvise the phase from memory.

| Phase | Owner | Skip when |
|---|---|---|
| 1. Should this exist? | `batman-new` (new project/feature) | Bug fix, or scope already settled |
| 2. Understand the ask | `brainstorming`, or `requirements-clarity` if requirements are the fuzzy part | Intent is unambiguous and small |
| 3. Read the real flow | `Explore` subagent (wide search) or codegraph tools | Already have the context |
| 4. Plan | `writing-plans`; plan mode for anything multi-file | Single obvious edit |
| 5. Pick the smallest rung | `ponytail` ladder — always active | Never |
| 6. Test-first | `test-driven-development` | Trivial one-liner, or `ponytail`'s single runnable check is enough |
| 7. Implement one slice | — | Never: one slice at a time, each ending verifiable |
| 8. Verify with evidence | `verification-before-completion` | Never |
| 9. Document | `references/documentation.md` | Nothing user-facing or non-obvious changed |
| 10. Commit | `commit-work` / `caveman-commit` | Never; small commits, don't push unless asked |

Debugging enters at `systematic-debugging`, not at phase 1.

**Fix root causes.** A report names a symptom. Before editing, find every caller
of the function you're about to touch; one guard in the shared function beats a
guard in each caller and leaves no sibling still broken.

## Ask, or default

These pull in opposite directions, so the tiebreak is explicit:

- **Different readings produce materially different work** → ask, before writing.
  Architecture, data model, scope boundaries, anything hard to reverse.
- **A sensible default exists** → take it, name it in one line, keep going. Never
  stall on a choice you can default and flag.
- **Uncertain about a fact** → verify it with a command, a doc, or a search.
  Never silently assume, never hand the lookup back to the user.

Batch the questions. Ask at the point the answer is needed, not up front, and do
everything that doesn't depend on the answer first.

## Subagents

A subagent starts cold and re-derives context — it is the expensive path, not the
cheap one. Spawn one only when **the reading is large and the answer is small**.

- Good: "find every place we build the auth header" (`Explore`), sweeping an
  unfamiliar tree, a long research read.
- Bad: work you already have the context for, anything needing conversation
  history, or a task whose output is as large as its input.
- Delegate with a **specific question and a stated output shape**, not a topic.
  A vague prompt returns a vague summary and the reading has to be redone.
- Read-only fan-out → `Explore`. Design → `Plan`. Both skip CLAUDE.md to stay
  small, so restate any constraint they must respect in the prompt itself.
- Never delegate the final verification. Confirm that yourself.

One custom agent exists, with a fixed output shape so the answer comes back
small. Prefer it over `Explore` for code work — it loads CLAUDE.md and
`rules/code.md`, so the constraints don't need restating.

| Agent | Use for | Returns |
|---|---|---|
| `test-runner` | running the suite, lint, or typecheck | `PASS`/`FAIL (n)` plus verbatim failures only |

Locating code and reviewing a diff go to `caveman:cavecrew-investigator` and
`caveman:cavecrew-reviewer` — both read-only, both compress their output. They
do not load CLAUDE.md, so restate any constraint in the prompt.

## Definition of done

Not done until all of these are true:

1. The stated ask is complete — not the easy part of it. Anything left out is
   named explicitly, with the reason.
2. Tests written and **run**, with output seen. "Should pass" is not passing.
3. Lint and typecheck clean.
4. Non-trivial logic leaves one runnable check behind — an `assert`-based
   `demo()`/`__main__`, or one small `test_*.py`.
5. Docs updated in the same change, in the right quadrant.
6. Diff read start to finish. No unrelated edits, no drive-by reformatting.
7. Claims match reality: if tests fail, say so with the output; if a step was
   skipped, say that.

Never report success from expectation. Evidence before assertion.

## Context

Quality degrades past ~100k. Treat context as the scarce resource it is.

- One session per feature. `/compact` between chunks, fresh session on a pivot.
- Read the part of the file you need, not the whole file.
- Prefer the `LSP` tool and codegraph over grep-and-guess — real symbol data,
  fewer wrong turns, less reading. `caveman:cavecrew-investigator` for wide
  location sweeps.
- If `.codegraph/` exists in the project, read `~/.claude/codegraph.md` for the
  tool table and use those lookups instead of scanning files.

## Reach for the real tool

Do not describe, approximate, or reimplement a capability that already exists:

- **Library or framework specifics, any version question** → Context7. Even when
  the answer feels known; training data lags.
- **UI actually works?** → Playwright. Drive it like a user; read the console.
  Don't eyeball the code and declare it working.
- **Facts, current events, unfamiliar tooling** → `WebSearch`/`WebFetch`,
  primary sources first; `research` skill when it needs depth or a written file.
- **Over-engineering suspected** → `/ponytail-review` on the diff,
  `/ponytail-audit` on the repo.
- **Diff written but not yet trusted** → `caveman:cavecrew-reviewer`. Tests,
  lint, typecheck → `test-runner`. Neither can edit, so the report comes back
  honest.
- **Security is designed in, not bolted on.** For each feature answer: who may do
  this, what inputs exist, what can be abused, what data is sensitive. Then still
  do the final pass on critical flows.

## Security floor

Never simplify away: validation at trust boundaries, error handling that prevents
data loss, authz checks, secrets hygiene (never in prompts, never in the repo),
accessibility basics. `ponytail` shortens solutions, never these.
