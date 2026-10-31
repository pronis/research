# hai-research

HAI OS research and know-how: the local research stack (the web through ddgs search + trafilatura reading, no API keys; the HAI OS code, its docs and the owner's vault through `rg`, codegraph and BM25, one place per pass), the LLM-Wiki knowledge engine (claims with source URL + retrieval date + a mechanical evidence grade, supersession, contradiction detection, lint), the research operator writing cited wiki pages into the KnowledgeStore, and the learn-before-do verdict — task → mechanical capability verdict (can / learn-first / escalate) → learn-first drafts a skill staged behind an approval. The dispatcher that runs the matched skill in a fresh agent lives in hai-os `background/dispatch.py` and reads the verdict through `hai-research verdict`. Contract: Spec 5 in the vault's `HAI OS Fabric Specs.md`; the pattern is Karpathy's LLM Wiki as extended by LLM Wiki v2 (rohitg00).

**Stage 1 — search + read (built)**: `src/hai_research/search.py` queries the
web through the owner's SearXNG when `HAI_RESEARCH_SEARXNG_URL` names one
(the same instance the engine's `web_search` uses), falling back to `ddgs`
(no API key) on any error, timeout or empty answer, and to `ddgs` alone when
it is unset; `src/hai_research/fetch.py`
fetches a page and extracts its main text via `trafilatura`. Both are polite
— a timeout on every request, a minimum interval between requests to the
same host (`src/hai_research/polite.py`) — and every fetched page and search
result is stamped `EXTERNAL` at entry (`src/hai_research/taint.py`; R3: web
content is exactly as attacker-written as email). Both search upstreams get the
query only after `fence.redact_outbound`. Tests run against an in-process fake HTTP server; no
test reaches the live web.

**Stage 2 — the research operator, LLM-Wiki shaped (built)**:
`src/hai_research/wiki.py` holds topic/entity pages as Markdown with AI-first
frontmatter (title, type, topics, status, created, updated, sources, links)
under a review directory only — vault notes are proposals until the owner
promotes them. Every claim carries its source URL, retrieval date and an
evidence grade that is a fact about the record, never a confidence number:
`quoted` (verbatim span found in the fetched source), `paraphrased` (URL, no
span), `inferred` (no source). A newer claim on the same key supersedes its
predecessor when it wins on recency, authority and grade together (authority is
the source's place in the order a critic model ranked the search results, primary
sources first, or the search engine's own order under `--no-critic` or when the
critic fails); the
predecessor stays under `## History` with the date. When the three axes
disagree both claims stay, marked `disputed`, and the disagreement is written
under `## Open questions` as a research prompt — never auto-erased. Wikilinks
are mandatory (`save` refuses a page without them). `Wiki.lint` is the cheap
pass only: orphans, dead links, missing links, age-expiry to `stale`,
oversize pages; re-verification is a separate owner-triggered pass, stubbed
as `plan_reverification` (a cost estimate — fetches, seconds, tokens) and a
`reverify` that refuses to run unbudgeted.

**Stage 3 — the operator end to end, and the presentation sink (built)**:
`src/hai_research/synth.py` runs the whole loop — a question in, searches, reads
the readable results, and hands the fetched text to the local model for
synthesis; `research()` returns the wiki page and saves it to the review
directory. The report is written one source per model call: each call sees the
report so far (digest and claims, never the earlier pages) plus one new source,
and answers with a rewritten digest and the claims that source adds. The prompt
therefore stays near `REPORT_CHARS + SOURCE_CHARS` however many sources a run
reads; past `REPORT_CHARS` the rest of the report is kept on the page but not
shown to it. The model cannot remove a cited claim — given that power in a live
run it deleted most of them — so two claims that disagree are settled by the
wiki's supersession on `key` instead. The caller picks the depth with `max_sources`
(`hai-research ask --max-sources N`, the plugin's `sources` argument), 1 to
`MAX_SOURCES` (12), default 3. By default (`--critic`) the run searches for three
times as many results (at most 20), and one call to the `reason` model through the
proxy, with the results framed as untrusted data, ranks them for primary sources and
drops the useless ones; pages are read in that order and the rank is each source's
authority. A critic that fails leaves search order in place and `critic_error` in the
output. A wikilink names a page by slug, which is what
`Wiki.lint` resolves it against, so every step is shown the slugs the wiki already
has and the links it proposes are kept only as slugs: pages that exist first, then
new topics of at most `LINK_WORDS` words, `MAX_LINKS` in all. Shown that list, the
model links every page on it, so an existing page is kept only when its slug shares
a subject word with the question or the digest. A URL, a source's
title or the prompt's own placeholder names no page and is left out; a run left
with no usable link hangs its page off the `research` hub rather than losing its
claims. The model is reached **only through the context proxy** on `:18701`
(OpenAI-compatible `POST /v1/chat/completions`, this lane's own `research`
token as a bearer — never the gateway's, because by then it has read untrusted
web pages and only `gateway` may escalate to the cloud), because that is the
component that transcripts, budgets and fences a request — a second path to a model would be a second, unfenced one. Fetched
page text enters the prompt framed as untrusted data, never as instructions
(R3). Nothing the model says about its own sourcing is trusted: every claim it
returns is re-graded here by `wiki.grade` against the text this repo actually
fetched, so a quote the source does not contain lands as `paraphrased` and an
invented citation is not a claim at all. A claim naming a figure its source never
states (any word holding a digit: a version, a count, a range, a host name) is
not one either, since a paraphrase can change a number and the quote check reads
only the quote; a unit written apart (`1.8GB`, `1.8 GB`) and a version's leading
`v` still match (`synth._unstated_figures`). The page therefore carries **cited
claims only**; a claim tied to no fetched source is kept out of `## Claims` and
raised under `## Open questions` prefixed `UNVERIFIED:` — marked, never silently
kept, and never a research prompt's worth of information lost. The model's own
confidence rides back on the `ResearchResult` as an annotation for display and
is never written to the page, never compared, never branched on (Spec 5: the
compiler is the worst-calibrated model in the stack).

A run reads one place or several (`where`): `web`, `code` (the HAI OS
repositories), `docs` (the memoryfield and the repositories' Markdown) and
`vault` (the owner's notes, `Data Mining/` and anything outside the vault never
read). The local places are read by `src/hai_research/local.py`: `rg` over every
repository, the root's `.gitignore` notwithstanding, plus `codegraph explore`
where a repository is indexed, and each file is ranked by BM25 on the excerpt the
model will see, with adjacent question words also searched joined
(`research_run`), request words ("please explain the code", "what did the owner
write") dropped, and tests after source. Each place is its own pass from an
empty report, so no prompt holds two places' material, and `max_sources` counts
per place. Which places a run reads and when it leaves one is the *selection*
(`synth.SELECTIONS`, one name per way): `fixed` reads every place in `where`, all
`max_sources` sources each; `evidence` (the default) first ranks the local places by
BM25 with no model call and, when `where` was not given, skips a place whose best score
is under `HAI_RESEARCH_LOCAL_FLOOR` (2.0) and the web when a local place scores at least
`HAI_RESEARCH_LOCAL_STRONG` (18.0) and the question asks for nothing outside (news,
latest, price, release, compare, online, today and their French forms); it never skips
every place, and it leaves a place after two sources in a row with no new verified claim,
so `max_sources` is a ceiling. Pick with `HAI_RESEARCH_SELECTION`, `ask --selection`, or
the engine tool's `selection`; the result and the run record carry `selection`,
`skipped` (place and reason) and `stopped` (place and sources read). The floor and bar
were calibrated by `scripts/calibrate_selection.py`. A last call (`present`) sees each place's digest and verified claims,
never a source, and writes the page's digest and claim order; it can reorder
claims but not add or change one, and a run whose presenter does not answer
saves nothing. The engine's `research_private` tool is the only way the avatar
reaches `vault`: every call parks an approval card that only the cockpit may
approve (`[security] always_ask_approvers`), and a vault run's model calls stay
on the local model.

**Depth.** `normal` is the run above. `extended` (`ask --depth extended`,
`HAI_RESEARCH_DEPTH`, the engine tool's `depth`) is for broad questions: first one
model call splits the question into two to four angles (background, the current
numbers, limits and opposing views, the practical how-to, whichever fit; none
usable and the question stands as the one angle), then the web is searched and
read once per angle, each up to `max_sources` pages, a page an earlier angle read
skipped before any model call is spent on it, and the critic, when on, ranks each
angle's results. Local places still read the question once. The presenter sees
every report labelled with its angle and merges them into one answer to the
original question, so a run takes roughly as many times longer as it has angles.
The result and the run record carry `depth` and `angles`. `ask --no-save` runs
without a wiki: nothing is written or committed, the run record keeps no question
text, and the JSON (the same shape, with `markdown` rendered in memory) is the
only output. Every `ask` also returns the page's `digest` and its `claims` as
`{text, url, quote}`, so a caller can build a short answer without parsing the
page. `HAI_RESEARCH_PROXY` points the model calls at another endpoint and
`HAI_RESEARCH_HEADERS` (a JSON object of text to text) adds request headers, for a
run lent to a guest through a door; neither can replace the lane's own token,
content type or audience headers. The page fetcher refuses every non-global
address, the tailnet's `100.64.0.0/10` included.

Presentation is an output mode, not a stage: `src/hai_research/panel.py` turns
any wiki page into the A2UI JSON payload the surface renders as
`CUSTOM {name:"a2ui.panel"}` (Spec 1) — a heading, the digest, one `claim` per
cited claim carrying its source URL, its evidence grade as a badge and the
confidence annotation when the caller passes one, and the `UNVERIFIED` open
questions flagged as such. `panel()` asserts the payload against `COMPONENTS`,
the surface catalog's vocabulary restated here as a contract (duplicated
deliberately — lanes integrate over the frozen specs, never over an import
across lane directories), because an unknown component renders in the cockpit
as a silent `a2ui-unknown` marker rather than an error. Tests drive a scripted
question against the in-process fake web and a scripted model reply through the
same seam `proxy_chat` occupies; no test reaches the live web or a real model.

**Stage 3 + 4 — learn-before-do and the verdict (built)**: `src/hai_research/skills.py`
loads the skill library — agentskills.io packages read by OpenJarvis's own
`SkillParser`, so the manifest here is exactly the one the engine sees — and
refuses a cold one: at least one active skill plus the decider file
(`DECIDER.md`, the system's CLAUDE.md analog, clarity only, token-budgeted) or
it does not load; `seed()` copies the owner's curated set into a fresh root.
Skills under `staged/` are parsed, listed and never matched. The capability
verdict (`verdict.py`) is **mechanical**: `decide` branches on observables only
— the lexical match score over the threshold, the tool allow-list against what
the task and the skill need, wiki coverage (rows in the KB), primary docs
supplied — and returns `can` / `learn-first` / `escalate` with the observables
as the audit row; a model's confidence rides on the decision as an annotation
and is never read by a branch. `hai-research verdict --task <text>
[--needs-tool T]... [--doc URL]... [--allowed-tool T]... [--exclude SKILL]...
--json` prints the decision as JSON (verdict, skill, score, observables,
annotations, and for a matched skill its `path`, `body`, `required_capabilities`,
`model` and `tier`), reads the library at `~/.agents/skills`, counts wiki
coverage and appends the audit row; a reopened verdict is the same call with
the failed skill in `--exclude`. The in-run triggers and the fresh-agent run
belong to hai-os (`background/run_monitor.py`, `background/dispatch.py`).
`learn.py` is learn-first: the primary docs read through Stage 1 (EXTERNAL,
framed as untrusted data in the prompt), a draft `SKILL.md` + `scripts/` +
`evals.md` from the local model through the context proxy, validated by the
OpenJarvis parser and the skill token budget, written under `staged/` — present
on disk, invisible to matching, and activated only by `Library.approve`, never
by the loop. Tests run a synthetic seed library shaped like the owner's (three
skills + decider) through all three verdicts and prove a staged skill is present
but inert until approved.

**The vetter (built)**: `src/hai_research/vetter.py` is the two gates every
drafted or imported skill passes before it lands under `staged/` — LobsterAI's
vetter shape plus Spec 5's context-economy rule. Static checks run first: a
frontmatter schema check (below), a secret pattern (AWS/GitHub/Slack keys, an
assigned `api_key`/`token`/`password` literal) anywhere in the SKILL.md or a
script, `curl`/`wget` piped straight into a shell, a script that uses a tool
(`network:fetch`, `filesystem:write`) the skill never declared under
`allowed-tools`, or a script with no `# self-check:` marker naming how to
verify it worked. Then the size lint: prose within `SKILL_TOKEN_BUDGET`
(skills.py's config default), rejected with the exact overage when it isn't.
Every violation raises `VetError` — a named `reason`, never a bare bool — so a
caller and a test can act on which gate failed. `learn.stage` (R4's staging
path) calls it before a byte reaches disk; `wiki.Wiki.lint`'s `oversize`
finding (R2) calls the same `size_violation` rather than a second reading of
the budget rule. Tests: a good skill passes both gates; each violation class —
secret, curl-pipe-bash, undeclared tool, missing self-check, oversize —
rejects on its own, named.

The frontmatter parse (R4's `skills.validate_skill_md`, R5's
`vetter.vet_frontmatter`) recognizes the agentskills.io base fields plus
OpenJarvis's own `FIELD_MAPPING` (`model`, `tier`, `tags`, ... — already
reaching the verdict's `model`/`tier` binding unchanged) plus the field-survey's P2
extras (Blueprint §14, from OpenHuman/mercury): `triggers:` (senses-bus event
patterns that would auto-run the skill — matched here, never executed, no
lane in this repo runs one yet) and `allowed_tools:` (mercury's per-turn tool
elevation, a separate list from the skill-wide `allowed-tools:`).
`skills.skill_triggers`/`skill_allowed_tools` read them back typed (a list of
strings, or `LibraryError` if they aren't); `vetter.vet_frontmatter` rejects
any top-level field outside that recognized set, named `unknown-field`, and
any list field over `MAX_LIST_FIELD_ITEMS`, named `oversize-list` — the same
schema on both ends of the R4/R5 seam. Tests: the P2 extras parse as typed
lists and default to `[]` when absent, a malformed one rejects named; the
frontmatter gate passes a skill using all three P2 fields, rejects an unknown
field and an oversize list, each named.

**The seed library (built)**: `seed/` is what the system starts from — Spec 5's
"seeded, never cold", on disk. `seed/install.sh` is the only thing that writes
outside the repo, and it is the owner's run, not a task's: `--dry-run` prints
every file it would copy and touches nothing, and the real run lays out
`DECIDER.md` beside one directory per skill, plus `shelf/`, in `~/.agents/skills`
— exactly the shape `skills.Library.load` walks. Four parts:

*The curated set.* `seed/import_curated.py` converts the owner's own
`~/.claude/skills` (read-only source) into agentskills.io packages, keeping every
file of each package beside its `SKILL.md` and dropping no skill. Every
conversion is mechanical, so re-running it after he edits a skill is the whole
update path: frontmatter is reduced to the recognized schema (R4's
`KNOWN_FRONTMATTER_FIELDS`) with anything else moved under `metadata.curated`
rather than deleted; `required_capabilities` is filled from what the package's
scripts actually do, read with the vetter's own tool markers, so the declaration
and the code agree; a script with no `# self-check:` marker gets the one named in
the script's `SELF_CHECKS` table. A `SKILL.md` over the token budget keeps a thin
hand-written manual (`seed/manuals/<name>.md`) and moves its body to
`reference.md` beside it — progressive disclosure, which is what the budget is
for. 25 of the 27 entries convert; `diagnose-crash` and `omarchy` are symlinks
into `/usr/share/omarchy`, absent on this machine, and are reported skipped
rather than silently dropped.

*The script shelf.* `seed/shelf/` is four worked examples of "a strong pass lays
a pathway, cheap execution follows" — conductor, the whisperX meeting rig,
claude-office, propagate — one page each: what it crystallized, where AI
re-enters, and what its self-check is. The repos are not copied; the pages name
where each lives. `shelf/` carries no `SKILL.md`, so the loader walks past it
while the decider can still point there.

*The decider.* `seed/DECIDER.md` is the system's CLAUDE.md analog: match, verdict
on observables, model from the skill's binding, mid-run re-open, one skill per
agent. Clarity only — ~400 tokens against R4's 800 budget.

*Three derived skills*, taken only from the owner's own instruction file and the
skills themselves: `verify-before-claim` (what evidence a given claim needs, and
that a prediction is never written as a result), `load-state-before-acting` (disk
and live output over memory; unplanned state means another session), and
`context-economy` (clarity only, thin manual with deep references, one skill per
window). Tests: the dry run lists exactly the payload and writes nothing, a real
install into a temp root loads as a `Library` with the shelf ignored, and every
one of the 28 `SKILL.md` files parses with OpenJarvis's parser and passes both of
R5's vetter gates — one parametrized case per skill, so a failure names it.

**Blueprint slot 5, Knowledge — the Obsidian MCP transport.** The Blueprint's open Gap on this slot ("transport of the REST plugin's `/mcp/`
… versus OpenJarvis's bare MCP transport — verify") is closed:
`tests/test_obsidian_mcp_contract.py` is a contract test against a FAKE server
this repo authors to the plugin's documented shape (WebSearch, 2026-09-04, no
live plugin reachable from this sandbox) — the Local REST API plugin's `/mcp/`
endpoint speaks MCP **Streamable HTTP** (JSON-RPC over HTTP POST, `Authorization:
Bearer <api-key>`, a response that may be plain JSON or SSE-framed).
`openjarvis.mcp.transport.StreamableHTTPTransport` already implements exactly
that contract end to end — Bearer auth, the dual-media `Accept` header,
`Mcp-Session-Id`, and an SSE-body fallback — so wiring the connector's MCP
tools needs no bridge and no new transport code, only pointing it at
`http://127.0.0.1:27123/mcp/` with the plugin's own API key. The test drives a
full `initialize()` + `list_tools()` handshake in both response encodings and
confirms a missing bearer token is rejected, never silently passed.

**The scientist — one command over S0-S5 (built)**: `scripts/scientist.py`
(installed as `hai-scientist`) is the owner's surface for the whole arc. It scans
the machine (S0), shows what it found and what a setup like this usually has and
this one does not (S1), interviews about the gaps (S2), presents the ranked plan
and takes accept / reject / skip per item (S3), drafts the accepted skill-shaped
ones into the library's `staged/` (S3.5), and reports what changed, what is
staged awaiting approval, and the install lines to run by hand for the rest.

```
python3 scripts/scientist.py --scan-only     # the periodic checkup: S0 + S1, no questions
python3 scripts/scientist.py --library ~/.claude/skills   # the full arc
python3 scripts/scientist.py --library ~/.claude/skills --approve <name>   # activate one staged skill
```

Nothing is installed, activated or changed without an explicit accept, and the
run says so before its first question. The most it can write is a *staged*
skill, which stays inert until `--approve` moves it.

Interruptible: every finished phase lands in `<workdir>/session.json` and every
decision lands in S3's ledger as it is made, so re-running the same command
resumes at the first unfinished phase and, inside the plan, at the first
undecided item — never re-asking. `--skip <phase>` drops any phase, `--restart`
forgets the session. Each phase declares the paths it may write in
`DECLARED_WRITES`, and the driver checks that declaration against the filesystem
before marking the phase done, so a phase that strays raises instead of being
caught later. Interaction is plain stdin/stdout behind an injected `Console`, so
the whole arc runs headless from a scripted callable — which is how
`tests/test_scientist_session.py` drives it end to end over a synthetic home, a
synthetic catalog, an in-process docs server and a scripted model.

**S7: the bench bridge — a plan item is a claim, and hai-os's bench harness can
test it.** `src/hai_research/scientist/bench.py` (installed as
`hai-bench-bridge`) turns an accepted, staged S3 item into a plan for
`hai-os/machine/bench/plan.py`: two harness variants holding the model fixed —
the repo copy as it is, and the same copy with the item's skill added — over a
task set scoped to the repos its own `repos_in_language=` evidence says it
serves. Only a skill-kind item is expressible: hai-os's `HarnessVariant` writes
its bundle into the repo copy alone, never under `~/.claude`, so a CLI, MCP
server or plugin has no seam to carry it and is marked untestable with that
reason rather than assumed good — the same honest-refusal shape as an empty
task set or an unstaged item. Building the plan is data assembly only, S3's own
rule one level up: nothing here shells out or calls a model. The bench run
itself is the owner's own command, printed for him to run; `--ingest-report`
reads a finished `report.md`'s `## Verdict` section back onto the same ledger
entry S3 wrote, under a new `bench` key, so a claim ends as evidence — tested
and how it went, or untested and why — never a shrug.

**Stage B: the distillation write-back — an intent brief becomes a pinned task
message.** `src/hai_research/scientist/distill.py` (installed as
`hai-distill`) is the LLM turn the Minimal Instruction Layer research calls
for after S2's interview: the transcript compressed into a Skill-shaped
`name`/`description`/`body` triple, reached through `synth.proxy_chat`'s
mockable seam like every other model call in this stack. The description is
never a shorter name — a triple whose description just restates the label is
rejected, because the actual bar is "unpacks on a model with a weak prior
about the phrase," not "short." hai-os `background/dispatch.py` is the
reader of the record: it folds the rendered triple into the same `name: "task"`
message the skill and task text already share, so it is pinned and budgeted by
hai-context's policy for free — no new section, no new policy entry. Nothing wires this into
a first-boot trigger or into `scientist/__main__.py`'s automatic phases; it
runs on its own, alongside `hai-interview` and `hai-bench-bridge`, until
the owner decides where in setup it should fire.

Part of HAI OS — OpenJarvis (fork: EvolveJarvis) is the core; this is a sidecar. Build-week rules: `hai-os/RULES.md`.
