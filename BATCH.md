# Batch report — hai-research

One section per batch, written by the batch's closing verification task. Each section
records what landed, what was re-checked after every later commit, what is *not* verified,
and what only the owner can decide. `PROGRESS.md` is the per-task trail; this is the
per-batch reading of it.

## Batch 1 — Fabric Spec 5 research stack, Stages 1–4 plus the Knowledge slot (2026-09-04)

Verified at `096a4f6`, after every commit of the batch was in the tree. `openjarvis`
resolves through the `uv` path source to the evolve worktree at `9a58a09d`, so every
engine-facing test (SkillParser, KnowledgeStore, ObsidianConnector, ToolRegistry,
StreamableHTTPTransport) asserts against current engine source, not a vendored copy.

### Gate

`./.conductor-check` closing line, run here in a task's sandbox with
`UV_CACHE_DIR="$TMPDIR/uv"` (the default `~/.cache/uv` is read-only there):

```
OK: ruff pytest
```

`uv sync --locked` resolved, `ruff check .` printed `All checks passed!`, and
`pytest -q tests` printed `160 passed in 18.10s`. No test skipped.

### What landed

| Task | Commit | Observable re-run now | Result |
| --- | --- | --- | --- |
| R1 Stage 1 search + read, polite + EXTERNAL taint | `b0a33e7` | `pytest tests/test_search.py tests/test_fetch.py tests/test_polite.py` | holds — `9 passed in 3.45s` |
| R2 Stage 2 LLM-Wiki operator + KB tiers | `7dab5f3` | `pytest tests/test_wiki.py tests/test_kb.py` | holds — `14 passed in 0.18s` |
| R3 Stage 3 operator end-to-end + A2UI panel | `ad8072e` | `pytest tests/test_synth.py tests/test_panel.py tests/test_pipeline.py` | holds — `32 passed in 4.07s` |
| R4 verdict, learn-first staging, fresh-agent dispatch | `406f364` | `pytest tests/test_skills.py tests/test_verdict.py tests/test_learn.py tests/test_dispatch.py` | holds — `31 passed in 7.36s` |
| R5 vetter: two gates before staging | `ba0ce03` | `pytest tests/test_vetter.py` | holds — `10 passed in 0.15s` |
| R6 Code Mode, brokered subprocess | `a910985` | `pytest tests/test_codemode.py` | holds — `19 passed in 2.02s` |
| P2 SKILL.md extras: triggers, allowed_tools, model | `940d5f0` | `pytest tests/test_skills.py tests/test_vetter.py` (in the R4/R5 rows) | holds |
| R8 seed library + install | `789353c` | `pytest tests/test_seed.py`; `bash seed/install.sh --dry-run` | holds — `31 passed in 0.82s`; `would install 100 files into ~/.agents/skills` |
| KN1 vault → KnowledgeStore + MCP transport contract | `5518caf` | `pytest tests/test_vault.py tests/test_obsidian_mcp_contract.py` | holds — `8 passed in 1.77s` |
| KN2 review directory: git-backed passes, since, restore | `5dc1947` | `pytest tests/test_review.py`; `hai-changes since` on a fake dir | holds — `6 passed in 0.23s`; four passes printed grouped by kind |
| this commit | — | this report | — |

Per-file counts in the PROGRESS lines are the totals as of each commit; later tasks
added tests to files earlier tasks created (P2 added two to `test_vetter.py`, the
vetter added one to `test_wiki.py`), so a line's "N total" is historical, not a
current per-file count. Every file's tests pass now.

### Integration across the batch, re-run now

- **One question runs R1 → R2 page → R3 panel with every claim graded.**
  `tests/test_pipeline.py` drives one scripted question against an in-process HTTP
  server and a scripted model reply through the `chat` seam `proxy_chat` occupies:
  the two supported claims come back `QUOTED` / `PARAPHRASED` with the source URL
  each was fetched from, the unsupported one lands under `## Open questions` as
  `UNVERIFIED:` and never as a claim, the page round-trips through the wiki, and the
  A2UI event validates against the surface catalog contract (`validate(...) == []`).
  Model confidence rides on the result and is absent from the file on disk.
- **R4 returns all three verdicts on the synthetic seed, and the in-run trigger fires
  once.** `can` (skill matches, tools suffice), `learn_first` (no skill but docs
  reachable; and wiki coverage), `escalate` (nothing matches / allow-list too short).
  `RunMonitor` fires exactly one trigger per condition — consecutive failures reset on
  a success, a repeated identical call fires on the second call and not on a different
  one, the step budget fires on the step after the budget — and `reopen` drops the
  failing skill, recording `reopened: consecutive_failures 1 on git_tool`.
- **R5 rejects each violation class, named.** secret, curl-pipe-bash, undeclared-tool,
  missing `# self-check:`, oversize (with the exact overage), plus P2's unknown-field
  and oversize-list; a good skill passes both gates, and `size_violation` is the one
  lint R2's `Wiki.lint` reuses.
- **R8's install dry-run lists exactly the seed set, and every seed SKILL.md parses.**
  The dry-run prints 100 paths whose top level is exactly `DECIDER.md`, `shelf/` and
  the 28 skill directories — nothing else, nothing written (`seed/manuals/` is folded
  into the three skills that carry a `reference.md`, so it is not a payload entry).
  All 28 SKILL.md files parse with OpenJarvis's parser and pass both vetter gates, one
  parametrized case each.
- **KN1's fake-vault index excludes `Data Mining/`, and KN2's `hai-changes since`
  lists the fake passes.** `test_data_mining_is_never_indexed` holds against a vault
  fixture built under `tmp_path`; the console script, run on a throwaway review dir
  with one write per kind, printed `identity (1) / proposal (1) / skill (1) / wiki (1)`
  with the commit, date and `"<kind>: <note>"` subject of each.

### What stays unverified

- **No live web, no real model, no real vault, no real MCP plugin.** Everything above
  runs on in-process fakes: an `http.server` for the web, a scripted reply for the
  model at `:18701`, a `tmp_path` vault, a fake server built to the Local REST API
  plugin's documented contract. A task's sandbox has its own network namespace, so a
  service started outside it is unreachable — the first real run is the owner's, from
  the runbook, in his own environment.
- **`seed/install.sh` has only ever run `--dry-run`.** It is the one writer outside the
  repo (`~/.agents/skills`) and its real run is his.
- **`triggers` is parsed, never executed.** The field is validated and read back typed;
  no lane in this repo dispatches on a senses-bus event yet.
- **Dispatch's real runner is exercised only against a fake.** `/v1/managed-agents` on
  the surface gateway has not been called from here.
- **Wiki re-verification is a cost estimate, not a re-fetch.** `lint` reports staleness
  and prices the re-check; nothing re-reads a source.
- **Two curated skills do not convert.** `diagnose-crash` and `omarchy` are symlinks into
  an absent `/usr/share/omarchy`; `import_curated.py` reports them skipped, 25 of 27.

### What later batches may rely on

- The context proxy is the only path to a local model (`synth.proxy_chat`, replaced in
  tests by the `chat` seam); no lane in this repo talks to a model any other way.
- Every fetched page and search result carries `taint.EXTERNAL` from entry, and Code
  Mode's broker re-applies capabilities, taint and the approval gate to every inner
  call, so a program cannot launder a tool call past them.
- `verdict.decide` is the single escalation contract (`can` / `learn_first` /
  `escalate`, observables only, model confidence held as an annotation no branch
  reads). E7's router hook and B7's cloud upstream consume this verdict; neither
  should re-derive one.
- `review.ReviewDir` is the one background-pass mechanism: R2 drafts, R4 staged skills,
  AL2 identity drafts and BG1 proposals all commit through `write(kind, ...)` and are
  queryable with `hai-changes since`.
- `vetter.vet_static` + `vet_frontmatter` + `size_violation` are the shared gates; a
  new writer of skills calls them rather than adding a check of its own.
- `skills.Library` / `KNOWN_FRONTMATTER_FIELDS` is the agentskills.io schema as this
  repo reads it, and `seed/` is the library the system starts from.

### Decisions only the owner can take

- **When the seed library is installed for real**, and whether `~/.agents/skills` is the
  root (`install.sh` writes there today) — it overlaps his existing curated set.
- **Whether the two skipped curated skills matter.** `diagnose-crash` and `omarchy`
  need `/usr/share/omarchy` present; re-import after installing it, or drop them.
- **The first real-corpus and real-vault runs**, including pointing `vault.py` at
  `~/Documents/vault` and the Obsidian Local REST API bearer token. No task may hold
  a credential.
- **`publish:` stays a metadata field the index never filters on** — the loci gate is
  his alone; changing that would make the connector a second silent publish switch.
- **Merging this into whatever consumes it** (router hook, background lane) and the
  push of this repo: tasks commit locally only.
