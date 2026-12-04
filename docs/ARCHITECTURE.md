# hai-research — ARCHITECTURE

## What it owns

Spec 5: knowing things, and learning before doing. The local research stack (ddgs search, trafilatura reading, no API keys), the LLM-Wiki knowledge engine, the operator that writes cited wiki pages, the learn-before-do verdict, the skill library and its vetter, and the scientist lane that reads what is actually installed on this machine.

It owns **the capability verdict** — `can` / `learn-first` / `escalate` — for the whole composition. No other lane invents escalation logic: the engine's router hook consumes this verdict, and the cloud upstream is transport only.

Callers do their own work: a wiki page is a _proposal_ in a review directory until the owner promotes it, and a drafted skill is staged behind an approval, present but inert.

The lane runs on **divide and conquer**: plain code searches, reads, chunks and keeps the books, and the local model sees one piece per call (`synth.py` folds one source at a time into the page so far). A deeper run is longer, never a larger call. A run can look in several places (the web, our code, our documents, the owner's vault); each place gets its own pass with its own report so far, and a final presenter call, which code never skips, writes the page's digest and orders the verified claims. hai-os's prospecting jobs reuse the pattern, and this lane's `ddgs` and `trafilatura` through a subprocess (`hai-os/docs/research.md`).

## Contract

- Spec: Spec 5 (LLM-Wiki, learn-before-do). The pattern is Karpathy's LLM Wiki as extended by LLM Wiki v2 (rohitg00).
- Port: none. Models are reached only through `hai-context` on `:18701`.
- Auth: the shared local token, when it calls `:18701`.

## How it enters OpenJarvis

`hai-research verdict --json` answers the capability verdict to hai-os's dispatcher (`background/dispatch.py`), which runs the matched skill in a fresh agent through `run_tier`; this repo launches no agent.

`[plugins] modules = ["hai_research.plugin"]` → `ToolRegistry` key `research`, so any turn (avatar, cockpit, voice) can start a run by calling a tool.

## Seams

| seam | direction | contract |
| --- | --- | --- |
| web | in | `search.py` (the owner's SearXNG when `HAI_RESEARCH_SEARXNG_URL` is set, ddgs as the fallback and when it is unset) and `fetch.py` (trafilatura), both paced by `polite.py`. Every result is stamped `EXTERNAL` at entry (`taint.py`) — web content is exactly as attacker-written as email. Tests run against an in-process fake HTTP server; no test reaches the live web. |
| web | out | the query and the URL are the only requests this repo opens that `hai-context` never sees. `fence.py` redacts the query (before SearXNG and before ddgs alike) and refuses a URL carrying a secret, using a copy of `hai_context.egress.PATTERNS` — that file stays the source of truth, and `tests/test_fence.py` fails when the copies drift. No spend cap and no ledger row on these two: hai-context has no write endpoint for either. |
| local places | in | `local.py`: `code` (codegraph over indexed repos, `rg` over the rest), `docs` (the memoryfield's pages and the repos' Markdown), `vault` (`rg` over the owner's vault, `HAI_RESEARCH_VAULT`, never `Data Mining/`, `~/whatsapp` or a symlink out of it). Plain code, stamped `LOCAL`. The critic never sees a local place, so no local text reaches the cloud lane. |
| model | out | `:18701` only. Never a model endpoint directly, so the egress fence and the ledger see every call. |
| verdict | out | `verdict.decide` branches on observables only and returns `can` / `learn-first` / `escalate` with those observables. Mechanical, never a self-report. This is the one escalation contract. |
| verdict | in | `hai-research verdict`: the dispatcher in hai-os asks it, the audit row lands in `var/review/verdicts.jsonl`. |
| skill staging | out | `vetter.py`'s two gates before staging; a staged skill is inert until approved. |
| engine tools | in | `plugin.py`'s `research` tool. It never blocks the turn: `verdict.decide` first — a question the installed library covers answers `can` and no web run is paid for — then hai-surface's `research.run` on `:18700`, carrying the model's own choice of `sources` (1-12, default 3) and `where` (`web`, `code`, `docs`; default all three; the verdict runs only when `web` is in it) and an optional `selection` (`fixed` or `evidence`, see the README), which already owns the one-run-at-a-time slot and broadcasts the finished page as an `a2ui.panel`. |
| private research | in | `plugin.py`'s `research_private` tool searches the vault alone. It is `requires_confirmation`, and EvolveJarvis's `approval_policy.ALWAYS_ASK` makes every call park for the owner. It connects with the engine's `gateway` token: hai-surface refuses a vault run from any principal but `cockpit` and `gateway`, and sends its page to the cockpit only. |
| review directory | out | `review.py` — one git repository, every background pass a commit. |

## Modules

| path | what it is |
| --- | --- |
| `src/pronis_research/search.py`, `fetch.py`, `polite.py`, `taint.py` | Stage 1: search, read, pace, taint |
| `src/pronis_research/wiki.py` | Stage 2: the LLM-Wiki engine — claims, grades, supersession, `lint` |
| `src/pronis_research/local.py` | Stage 1, local: code, documents and the vault as pages, no model |
| `src/pronis_research/synth.py` | Stage 3: a question in, a cited wiki page out, from the local model, one pass per place then the presenter |
| `src/pronis_research/plugin.py` | the engine-facing `research` tool (`[plugins] modules`), verdict first, run in the background |
| `src/pronis_research/panel.py` | the presentation sink: a wiki page as an A2UI panel payload |
| `src/pronis_research/review.py` | the review directory, one commit per background pass |
| `src/pronis_research/verdict.py` | the mechanical capability verdict |
| `src/pronis_research/learn.py` | Stage 3's learn-first: read the primary docs, draft a skill, stage it |
| `src/pronis_research/vetter.py` | the two gates every drafted or imported skill passes |
| `src/pronis_research/skills.py` | the skill library — seeded, never cold, one decider file on top |
| `src/pronis_research/verdict.py` | Stage 4: the mechanical capability verdict (`can` / `learn-first` / `escalate`) |
| `src/pronis_research/hai_changes.py` | `hai-changes since <ref\|date>` — what background passes did while the owner was away |
| `src/pronis_research/scientist/` | S0–S7: inventory, gaps, interview, plan, populate, adoption, bench — one arc with a person present |
| `seed/` | the seeded library: `catalog`, `manuals`, `shelf`, `skills`, and `DECIDER.md` |

## Gate

`./.conductor-check` — `uv sync --locked`, `ruff check .`, `pytest tests`, then a dirty-tree check. Closes with `OK: ruff pytest`.

## What breaks it

- A second escalation decision appearing in another lane. The verdict is one contract; a fork of it is a rule violation (`hai-os/RULES.md`).
- A model reached directly instead of through `:18701` — the ledger and the egress fence both stop seeing the call.
- SearXNG down or answering empty: search quietly falls back to ddgs, so a run still works but on one backend again. ddgs changing shape breaks that fallback.
- The `EXTERNAL` taint being dropped anywhere between `fetch.py` and a prompt.

## Decisions

`BATCH.md` — the batch reports; installing the seed library for real was still open on review day. `seed/DECIDER.md` — the system's own match/verdict rules.
