# hai-research — ARCHITECTURE

## What it owns

Spec 5: knowing things, and learning before doing. The local research stack
(ddgs search, trafilatura reading, no API keys), the LLM-Wiki knowledge engine,
the operator that writes cited wiki pages into the `KnowledgeStore`, the
learn-before-do dispatcher, the skill library and its vetter, and the scientist
lane that reads what is actually installed on this machine.

It owns **the capability verdict** — `can` / `learn-first` / `escalate` — for the
whole composition. No other lane invents escalation logic: the engine's router
hook consumes this verdict, and the cloud upstream is transport only.

Callers do their own work: a wiki page is a *proposal* in a review directory
until the owner promotes it, and a drafted skill is staged behind an approval,
present but inert.

The lane runs on **divide and conquer**: plain code searches, reads, chunks and
keeps the books, and the local model sees one piece per call (`synth.py` folds
one source at a time into the page so far). A deeper run is longer, never a
larger call. hai-os's prospecting jobs reuse the pattern, and this lane's
`ddgs` and `trafilatura` through a subprocess (`hai-os/docs/research.md`).

## Contract

- Spec: Spec 5 (LLM-Wiki, learn-before-do). The pattern is Karpathy's LLM Wiki
  as extended by LLM Wiki v2 (rohitg00).
- Port: none. Models are reached only through `hai-context` on `:18701`.
- Auth: the shared local token, when it calls `:18701`.

## How it enters OpenJarvis

`KnowledgeStore` rows under provenance `research:<topic>`, written by `kb.py`.
Fresh agents are launched through the gateway's `/v1/managed-agents`, one per
task, with exactly one matched skill in context.

`[plugins] modules = ["hai_research.plugin"]` → `ToolRegistry` key `research`,
so any turn (avatar, cockpit, voice) can start a run by calling a tool.

## Seams

| seam | direction | contract |
| --- | --- | --- |
| web | in | `search.py` (ddgs) and `fetch.py` (trafilatura), both paced by `polite.py`. Every result is stamped `EXTERNAL` at entry (`taint.py`) — web content is exactly as attacker-written as email. Tests run against an in-process fake HTTP server; no test reaches the live web. |
| web | out | the query and the URL are the only requests this repo opens that `hai-context` never sees. `fence.py` redacts the query and refuses a URL carrying a secret, using a copy of `hai_context.egress.PATTERNS` — that file stays the source of truth, and `tests/test_fence.py` fails when the copies drift. No spend cap and no ledger row on these two: hai-context has no write endpoint for either. |
| model | out | `:18701` only. Never a model endpoint directly, so the egress fence and the ledger see every call. |
| `KnowledgeStore` | out | `kb.py` — provenance `research:<topic>`, a `tier` field (`source` above `wiki`) enforced in ranking so a page never outranks its own evidence; `inferred` rows cut from `for_wiki_generation` retrieval; superseded claims dropped from the index. |
| verdict | out | `verdict.decide` branches on observables only and returns `can` / `learn-first` / `escalate` with those observables. Mechanical, never a self-report. This is the one escalation contract. |
| managed agents | out | the gateway's `/v1/managed-agents`; the `Dispatcher` keeps nothing between tasks. |
| skill staging | out | `vetter.py`'s two gates before staging; a staged skill is inert until approved. |
| engine tools | in | `plugin.py`'s `research` tool. It never blocks the turn: `verdict.decide` first — a question the installed library covers answers `can` and no web run is paid for — then hai-surface's `research.run` on `:18700`, carrying the model's own choice of `sources` (1-12, default 3), which already owns the one-run-at-a-time slot and broadcasts the finished page as an `a2ui.panel`. |
| review directory | out | `review.py` — one git repository, every background pass a commit. |

## Modules

| path | what it is |
| --- | --- |
| `src/hai_research/search.py`, `fetch.py`, `polite.py`, `taint.py` | Stage 1: search, read, pace, taint |
| `src/hai_research/wiki.py` | Stage 2: the LLM-Wiki engine — claims, grades, supersession, `lint` |
| `src/hai_research/kb.py` | wiki pages into the `KnowledgeStore`, with the anti-collapse rules |
| `src/hai_research/synth.py` | Stage 3: a question in, a cited wiki page out, from the local model |
| `src/hai_research/plugin.py` | the engine-facing `research` tool (`[plugins] modules`), verdict first, run in the background |
| `src/hai_research/panel.py` | the presentation sink: a wiki page as an A2UI panel payload |
| `src/hai_research/review.py` | the review directory, one commit per background pass |
| `src/hai_research/verdict.py` | the mechanical capability verdict |
| `src/hai_research/learn.py` | Stage 3's learn-first: read the primary docs, draft a skill, stage it |
| `src/hai_research/vetter.py` | the two gates every drafted or imported skill passes |
| `src/hai_research/skills.py` | the skill library — seeded, never cold, one decider file on top |
| `src/hai_research/dispatch.py` | Stage 4: one fresh managed agent per task, exactly one skill in context |
| `src/hai_research/codemode.py`, `_codemode_child.py` | Code Mode: one generated program instead of N tool-JSON round-trips, the child run alone |
| `src/hai_research/vault.py` | Blueprint slot 5: index the Obsidian vault into the `KnowledgeStore` |
| `src/hai_research/hai_changes.py` | `hai-changes since <ref\|date>` — what background passes did while the owner was away |
| `src/hai_research/scientist/` | S0–S7: inventory, gaps, interview, plan, populate, adoption, bench — one arc with a person present |
| `seed/` | the seeded library: `catalog`, `manuals`, `shelf`, `skills`, and `DECIDER.md` |

## Gate

`./.conductor-check` — `uv sync --locked`, `ruff check .`, `pytest tests`, then a
dirty-tree check. Closes with `OK: ruff pytest`.

## What breaks it

- A second escalation decision appearing in another lane. The verdict is one
  contract; a fork of it is a rule violation (`hai-os/RULES.md`).
- A model reached directly instead of through `:18701` — the ledger and the
  egress fence both stop seeing the call.
- `KnowledgeStore` ranking losing the `tier` field: a wiki page then outranks
  its own evidence.
- ddgs changing shape, or a single backend proving too thin. SearXNG is the
  documented upgrade, not built.
- The `EXTERNAL` taint being dropped anywhere between `fetch.py` and a prompt.

## Decisions

`BATCH.md` — the batch reports; installing the seed library for real was still
open on review day. `seed/DECIDER.md` — the system's own match/verdict rules.
