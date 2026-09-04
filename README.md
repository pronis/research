# hai-research

HAI OS research and know-how: the local research stack (ddgs search + trafilatura reading, no API keys), the LLM-Wiki knowledge engine (claims with source URL + retrieval date + a mechanical evidence grade, supersession, contradiction detection, lint), the research operator writing cited wiki pages into the KnowledgeStore, and the learn-before-do dispatcher — task → capability verdict (can / learn-first / escalate) → fresh agent launched with only the matched skill in context. Contract: Spec 5 in the vault's `HAI OS Fabric Specs.md`; the pattern is Karpathy's LLM Wiki as extended by LLM Wiki v2 (rohitg00).

**Stage 1 — search + read (built)**: `src/hai_research/search.py` queries the
web via `ddgs` (no API key, no new service), `src/hai_research/fetch.py`
fetches a page and extracts its main text via `trafilatura`. Both are polite
— a timeout on every request, a minimum interval between requests to the
same host (`src/hai_research/polite.py`) — and every fetched page and search
result is stamped `EXTERNAL` at entry (`src/hai_research/taint.py`; R3: web
content is exactly as attacker-written as email). SearXNG is the documented
upgrade for engine diversity when a single ddgs backend isn't enough — not
built in this stage. Tests run against an in-process fake HTTP server; no
test reaches the live web.

**Stage 2 — the research operator, LLM-Wiki shaped (built)**:
`src/hai_research/wiki.py` holds topic/entity pages as Markdown with AI-first
frontmatter (title, type, topics, status, created, updated, sources, links)
under a review directory only — vault notes are proposals until the owner
promotes them. Every claim carries its source URL, retrieval date and an
evidence grade that is a fact about the record, never a confidence number:
`quoted` (verbatim span found in the fetched source), `paraphrased` (URL, no
span), `inferred` (no source). A newer claim on the same key supersedes its
predecessor when it wins on recency, authority and grade together; the
predecessor stays under `## History` with the date. When the three axes
disagree both claims stay, marked `disputed`, and the disagreement is written
under `## Open questions` as a research prompt — never auto-erased. Wikilinks
are mandatory (`save` refuses a page without them). `Wiki.lint` is the cheap
pass only: orphans, dead links, missing links, age-expiry to `stale`,
oversize pages; re-verification is a separate owner-triggered pass, stubbed
as `plan_reverification` (a cost estimate — fetches, seconds, tokens) and a
`reverify` that refuses to run unbudgeted. `src/hai_research/kb.py` indexes
pages into OpenJarvis's `KnowledgeStore` (path dependency on the EvolveJarvis
worktree) with provenance `research:<topic>`, a `tier` field (`source` above
`wiki`) enforced in `retrieve`'s ranking so a page never outranks its own
evidence, `inferred` rows cut from any retrieval with `for_wiki_generation`,
superseded claims dropped from the index, and dedup by searching before
writing. Tests run on synthetic pages and an in-memory store.

**Stage 3 — the operator end to end, and the presentation sink (built)**:
`src/hai_research/synth.py` runs the whole loop — a question in, searches, reads
the readable results, and hands the fetched text to the local model for
synthesis; `research()` returns the wiki page and saves it to the review
directory. The model is reached **only through the context proxy** on `:18701`
(OpenAI-compatible `POST /v1/chat/completions`, the shared local token as a
bearer), because that is the component that transcripts, budgets and fences a
request — a second path to a model would be a second, unfenced one. Fetched
page text enters the prompt framed as untrusted data, never as instructions
(R3). Nothing the model says about its own sourcing is trusted: every claim it
returns is re-graded here by `wiki.grade` against the text this repo actually
fetched, so a quote the source does not contain lands as `paraphrased` and an
invented citation is not a claim at all. The page therefore carries **cited
claims only**; a claim tied to no fetched source is kept out of `## Claims` and
raised under `## Open questions` prefixed `UNVERIFIED:` — marked, never silently
kept, and never a research prompt's worth of information lost. The model's own
confidence rides back on the `ResearchResult` as an annotation for display and
is never written to the page, never compared, never branched on (Spec 5: the
compiler is the worst-calibrated model in the stack).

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

Part of HAI OS — OpenJarvis (fork: EvolveJarvis) is the core; this is a sidecar. Build-week rules: `hai-os/RULES.md`.
