# hai-research

HAI OS research and know-how: the local research stack (ddgs search + trafilatura reading, no API keys), the LLM-Wiki knowledge engine (claims with source + date + confidence, supersession, contradiction detection, lint), the research operator writing cited wiki pages into the KnowledgeStore, and the learn-before-do dispatcher — task → capability verdict (can / learn-first / escalate) → fresh agent launched with only the matched skill in context. Contract: Spec 5 in the vault's `HAI OS Fabric Specs.md`; the pattern is Karpathy's LLM Wiki as extended by LLM Wiki v2 (rohitg00).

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

Part of HAI OS — OpenJarvis (fork: EvolveJarvis) is the core; this is a sidecar. Build-week rules: `hai-os/RULES.md`.
