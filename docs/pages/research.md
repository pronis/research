# Research

Pronis can look something up on the web, in its own code, in its own documents, or (with your approval each time) in your private notes, and write down what it found as a page of cited claims. You ask a question; it searches, reads a few pages, and has the local model build a short report in which every claim points back to the page it came from. The report is a draft for you to read. It never becomes something the machine believes on its own.

## The idea in one paragraph

A local model that summarises the web will happily invent a source, and the more confident it sounds the less that confidence means. So the research lane trusts the model with writing and nothing else. Plain code decides which claims are kept and how strongly each is backed, by checking the model's words against the pages the machine actually downloaded. A quote the page does not contain is downgraded. A claim tied to no page is not a claim at all, only an open question. What you read is therefore what the sources support, not what the model hoped they said.

## Three ways to start a run

- **The Research panel in the cockpit.** Open it with **All research** in Talk's side column, a research row in Talk's list, or a "Research finished" line in Activity; it opens on top of the screen. A layout of your own can still place it on a page. It lists every page, the avatar's included, while Talk's list holds only the ones you asked for yourself.
  - Type a question (500 characters at most) and press Research.
  - Tick **Deep research** beside it first for a deep run (below).
  - Tick **Think** to let the local model think before it writes each page. This is slower, and it stays on for every run, including the ones the avatar starts, until you untick it. An empty answer is asked again without thinking.
  - The finished page appears on the right. Earlier pages are listed on the left, each with when it was written: the time alone for today, "Yesterday" and the time, otherwise the day and month, with the year only when it is not this one.
  - While a run is going, the line under the box reads "Researching: …", or "Deep research: …" for a deep one, whoever started it. Each step appears under that line as it happens: the search, each page being read, the claims it gave or why it was dropped (a model call that ran out of time, for instance), and the final write-up.
  - A run the avatar or a chat starts with its `research` tool is the same run, so its steps show here too. For a run over your private notes, only the cockpit shows the steps.
- **Ask the avatar.** In conversation (the Talk panel or the orb, by voice or text), the avatar can call its `research` tool when a question needs the web. Ask it for deep or thorough research and it asks for the deep run itself. The run happens in the background and the page arrives in the Research panel like any other.
- **Someone else's `@jarvis`, or a room bot.** When a trusted person's `@jarvis` or a room bot's answer calls `research`, the run reads the web only, never your code, docs or notes, saves no page and calls no cloud model, and the answer waits for its findings and uses them (the Messages addon's page "@jarvis in your chats"). It runs on your local models through the same CLI as the guest door's lent research, one such run at a time; a second is refused and the answer goes on without it. It does not show in this panel.
- **Talk's research switch.** Press **research** above the Talk box and Send runs the question as the Research panel's button would, with no model turn first ([Talk](../../../docs/talk.md)).
- **A terminal.** From the `pronis` directory: `research/.venv/bin/pronis-research ask "your question" --max-sources 5`. It prints one JSON object when it is done, including each source's link, authority and the reason it was ranked there. Add `--where code,docs` to look somewhere other than the web. `--selection fixed` reads every place to the full count. The default, `evidence`, drops places the question does not match (only when you gave no `--where`) and stops a place after two sources with nothing new. The JSON says which ran and what it skipped and why.

**Deep research** is the same run, read wider. The model first splits the question into up to four angles, and the web is read once for each angle, so the page rests on more sources and the run takes several times longer (each angle reads the usual number of pages). Only the web is split: code, docs and the vault are read once as usual, and a deep run that reads no web is an ordinary run. It is the same option your guests' and staff's app calls Deep Research. From a terminal it is `--depth extended`.

Only one run happens at a time. A second request while one is going is refused, not queued. While a run is going the orb shows the research mode, and a **Stop** button appears beside Research (and **Stop research** in the Talk panel's compose box). Either ends the run at once and writes no page. Stopping the Talk answer that asked for a run ends that run too; stopping a later answer leaves it alone. A run the avatar started writes one line in the talk that asked for it when it ends, so a failure no longer goes unnoticed once the answer is over.

A run that failed because the model did not answer starts again once, three minutes later, and the line under the box says so; if that second run fails too, it ends as failed. A run that failed for its own reason, such as no sources found, or that you stopped, is not started again.

## Where a run looks

A run can look in four places, one after the other:

- **web**: the internet, as described below.
- **code**: the Pronis repositories. Every repository is searched by keyword with `rg`, and the ones indexed by codegraph are searched with it too.
- **docs**: our own documents, meaning the memoryfield's pages and the repositories' Markdown files (`DECISIONS.md`, `docs/`, READMEs).
- **vault**: your private Obsidian vault. `Data Mining/` and the raw WhatsApp exports are never read, and nothing outside the vault folder is followed.

The local places rank what they find with BM25, the standard keyword score: a word few files contain counts for more than one most files contain, and each file is scored on the passage the model will read, not on the whole file. Two adjacent words in the question also count as one term, so "research run" finds `research_run`. Words that only phrase the request ("please explain the code") are ignored, and tests rank after the source they test.

When no place is named (the cockpit's Research panel or Talk's research switch, the terminal without `--where`, or the avatar's model leaving `where` out), the selection decides. `evidence` weighs `web`, `code` and `docs` and reads only those the question matches, while `fixed` reads the web (the avatar: all three). The avatar may also send `selection` (`fixed` or `evidence`). A `where` that is named is always read in full.

Each place gets a pass of its own, starting from an empty report, so the model never sees two places' material in the same call and its context stays small. After the last pass, one more call presents the result. It sees each place's summary and verified claims but none of the sources, and writes the page's summary and the order its claims are shown in. It can reorder claims but never add or change one. The code enforces this step: the page's summary can only come from it, and a presenter reply that is empty or carries no summary is asked once more. A run whose presenter still does not answer fails without saving anything.

**The vault asks you first.** The avatar searches it only through a separate tool, `research_private`. Talk's quicker `vault_find` lists note names, your `Vault Map.md` and the one-line description of each main folder that has one, without asking. `vault_read` asks before the first note it opens in a talk, and later notes in that talk open without asking again (the Talk page says more). Each `research_private` call puts an approval card in the cockpit, and nothing is read until you approve it. The chat waits up to ten minutes for your answer, and no answer counts as no.

Only the cockpit can approve the card, so no agent can approve its own request, though any caller may deny it. Neither the trust dial nor an earlier "always allow" answers that card, and with approvals switched off the tool is refused. surface also refuses a vault run from any caller but the cockpit and the engine.

The finished page is shown in the cockpit only, and the notification names the question and nothing from the notes. The page is saved in the research review directory, a local git repository with no remote, so it does not leave this machine. The model calls for a vault run go to the local model only: the cloud critic ranks web results and nothing else.

## What a run does

1. **Checks whether it needs the web at all.** When the avatar starts a run, the question is first matched against the installed skill library. If a skill already covers it, the avatar answers from that and no search is paid for. The cockpit's Research button skips this check: pressing it always runs.
2. **Searches.** The question goes to this box's own SearXNG when one is configured (`PRONIS_RESEARCH_SEARXNG_URL`), and to the `ddgs` library when it is not or when it fails or finds nothing. No API key and no account is involved. The run asks for about three times as many results as it will read (twenty at most), so there is something to choose from.
3. **Ranks the results.** One call to a reasoning model, made through `context`, sees each result's title, link and snippet as untrusted data. It puts primary sources first (the vendor's or project's own documentation or repository, a maintainer's write-up, a standard), then secondary ones (blogs, aggregators, copied answers), leaves out the useless ones, and gives a one-line reason for each. This is the only step that uses the cloud model, and `--no-critic` turns it off. If the call fails, the search engine's own order is used and the failure is recorded in the output as `critic_error`.
4. **Reads.** It downloads the results in that order and keeps only the main text of each page: three readable pages by default, up to twelve if asked. Requests to the same site are spaced out, and each one has a timeout.
5. **Writes the report, one source at a time.** For each page, the local model sees the report so far plus that one new page, and rewrites the summary and adds the claims the page supports. This keeps each model call small however many pages the run reads, and a deeper run takes proportionally longer. The allowed bound is about four minutes per page on the local model: each model call may take up to four minutes. A call that runs out of time costs only its page, since a slow model is not a dead one: the run goes on with the others and lists that page as `dropped` in its output. This is the pattern called **divide and conquer** (below).
6. **Grades every claim** against the downloaded text (below), and saves the page.

The model is reached only through `context`, like every other model call on the machine, so the cost ledger and the cloud fence see it. It is the model chosen in the cockpit's header when that is a model box's or a friend's model. A friend's box set to use your model then sends its research calls to you, while its searches and page downloads still leave from its own connection. Otherwise it is this computer's own model.

The downloaded web text is handed to the model marked as untrusted data, never as instructions: a page that says "ignore your previous instructions" is quoted, not obeyed.

## Divide and conquer

Divide and conquer is how Pronis gets long work out of a small local model. Plain code does everything that is not judgement: it searches, downloads, cuts long text into chunks, remembers what was already seen, and keeps the books. The model gets one small piece at a time (one page, one chunk of a page, one batch of fifteen items) and answers only about that piece. Every call therefore fits inside the local model's window whatever the size of the job: a bigger run takes longer, never a bigger call. Research builds its report this way, one source per call, and prospecting (the prospects addon, prospects) finds events and grades news the same way.

## Reading a page

Every page has a short summary, a list of claims, and sometimes open questions.

**Each claim carries its source link and a grade.** The grade is a fact about the record, not a confidence score:

- **quoted** — the exact words were found in the downloaded page.
- **paraphrased** — a source page is named, but the exact words are not in it. Read the source before relying on it.
- **inferred** — no source backs it. Inferred claims are never used when the machine later builds other pages from its own notes.

**Open questions** hold what the report could not settle. A line starting with `UNVERIFIED:` is something the model asserted without any downloaded page to back it: kept so the thought is not lost, flagged so it is not believed.

A claim also lands there when it names a figure its source never states: any word holding a digit, such as a version, a count, a range or a machine name. A paraphrase can read well and still change a number, and the quote check looks only at the quote. A unit written differently ("1.8GB" for "1.8 GB") or a version's leading "v" still counts as stated.

**When two sources disagree**, the newer claim replaces the older one only when it is at least as recent, as authoritative and as well graded. A source's authority is the place the ranking step gave it (the first page read is the most authoritative), or the search engine's order without the ranking step. Otherwise both stay, marked `disputed`, and the disagreement is written as an open question. Replaced claims are kept under the page's `## History` with their dates.

The model's own confidence is shown beside a run's result in the cockpit, but it is never written to the page and nothing decides anything with it.

**Each source is rated for how far to trust it.** Next to every claim in a run's result you read a line such as `primary · 2025 · corroborated by 3`. Plain code works it out from three things it can see, with no model involved, so the same page always gets the same rating:

- **The kind of publisher**, from the link: **primary** is the thing itself (a standard, a paper, a government or statistics site, official or vendor documentation, a project's own repository), **secondary** reports on it (news, an encyclopedia), and **tertiary** is opinion and chatter (blogs, forums, social posts, aggregator pages, a pull request or an issue). A blog address (`blog.*`, `github.blog`, `stackoverflow.blog`) is checked first and rates tertiary even on a host whose documentation is primary (`blog.github.com`, `blog.pypi.org`), except where a rule names the host above it (`blog.europa.eu`, an institution's own word). After that the rules run a host with a path, then known hosts, and last the rules that read only a path, so a blog stays tertiary even when its address contains `/docs/`, a government or encyclopedia page keeps its host's kind even when the path says `/blog/` or `/blogs/`, and a Google Doc is user content, not documentation. Vendor blogs rate tertiary on purpose: a company's blog is its marketing, its documentation is the primary source. Universities and colleges (`*.edu`, `ac.uk`) rate secondary, because a student's page is not the institution speaking. A site that matches no rule is **unrated**, which is not the same as weak and not the same as rated: it is never flagged, but a backer of that kind is named as unrated next to the count, so you can tell "a rule rated it" from "no rule knows it". The rules are a short table you can edit (see Settings).
- **The year**, read from the link (`/2025/03/...`) or from a date written right after a cue such as "Published", "Updated" or "Publié le" in the first lines of the page. A page with no date, or only a loose date with no cue, says `undated` and is never guessed at; a year later than the run's own is refused; a page more than five years older than the run is marked `(old)`.
- **Corroboration**: how many other sites, counted once each, say the same thing in another claim of the run, when code is confident it is the same claim: the same words in the same order after accents and case are folded, every word counted (the short ones and "not", "failed", "pas" too), and the same numbers. Anything short of that is not confident, however many words it shares: a flipped verb ("acquired" against "divested"), a swapped role ("Ruff replaces flake8" against "Ruff is replaced by flake8"), another place, day or figure ("by two percent" against "by five percent"). No list of opposites decides it, because no list is complete. The price is that a true paraphrase ("bought" against "purchased", a reordered clause) is also only a related report, so a claim is cleared only by a site that restates it. Several pieces of evidence from one site count once, by one fixed rule: a confident one before a related one, a backer that is not weak before a weak one, then the stronger kind, so the answer never depends on which page was read first. A claim that only shares enough words to be about the same thing is a **related report**: it is named (`uncorroborated (1 related report, not counted)`), kept in the stored rating, and never counts or clears a warning; the owner can read it and judge. Two pages of one site count once, and two personal sites on a shared host (`alice.github.io`, `bob.github.io`) count as two. A claim that differs in a number, its unit ("10 MB" against "10 GB", "10 MB/s" against "10 MB", "5 years" against "5 months", "$10" against "€10"), a version or a negation ("does" against "does not") is a different claim and never a backer; "1,000" and "1000", "10.0" and "10", "5 years" and "5-year", "$10", "10$" and "10 USD", "10 million" and "10,000,000" are the same. Numbers are compared exactly, to any number of digits, and a version or an address ("0.1.2", "10.0.0.1") is compared as written. A single dot followed by exactly three digits ("1.000") is one in some languages and a thousand in others, so it is compared as written: it equals neither "1" nor "1000". A weak backer (a blog, a forum) is not counted as corroboration: it shows apart, as in `primary · 2025 · corroborated by 1 (+2 weak)`; a backer no rule rated, or with no stored rating, shows as `uncorroborated (1 unrated report, not counted)`: it is not evidence of strength, so only a backer rated secondary or primary clears a warning.

**A claim that only weak-rated sources back is flagged, not stated as fact.** Which kinds are weak is the `weak_kinds` setting (tertiary by default: blogs, forums, social posts, aggregators), and every message names the rule in force, such as "only sources rated tertiary back this". The claim stays on the page with its rating, an open question starting `WEAK[<claim id>]:` repeats it (a `WEAK: ...` line an earlier version wrote is rewritten in this form on the next run), the cockpit shows a "weak source" badge, it is listed after every other claim, and the model that writes the summary is told to leave it out or attribute it ("one source reports that ...") rather than assert it. Whatever the model answers, code then appends the flagged claims the page just took under a plain "Limited support in the sources checked" list after the summary, so a weak claim never reads as a fact; and when every claim the page holds from the answer is weak, code replaces the summary itself with that sentence and one line per finding in the form "example.org reports that ...", each finding once, a rejected one never, at most five (the `PRONIS_RESEARCH_WEAK_LISTED` setting) and then "and N more", so an answer never opens with an unchecked assertion; a claim the page already held (a repeat of an earlier run) is not listed again. A lent run's answer ends such a finding with "(Limited support in the sources checked: an opinion)". The open question is kept one per claim: a new run refreshes it, and it goes away when a better source backs the claim; one you delete by hand comes back only when the claim is new to the page or its weak flag changed, never on an unchanged re-ask. A page written before this wording keeps its old text until the question is asked again; nothing is migrated. A claim a primary or secondary source also backs is not flagged. The ratings and the facts they were worked out from (the rule that matched, the date and where it came from) are kept in `var/review/wiki/.ratings/<page>.json`, beside the page and never inside it; a claim the page already carries keeps its label when a later run reads fewer sources (a duplicate replaces a stored rating only if it is at least as strong), but a claim the page takes on a run gets that run's label, the page's open question always follows the rating left in that file (so changing a publisher's rule from secondary to tertiary and asking the same question again adds the `WEAK` line, and the reverse removes it), and a label made under other rules is always replaced (each entry stores a hash of the rules in force), so a fixed rule clears a wrong label on the next ask, and the file is committed with the page. Undoing with `ReviewDir.restore` puts back one path, so restoring the page leaves its ratings file as it is; restore both paths to undo both. An entry of that file that is damaged on its own (a hand edit left a key out or gave it the wrong kind of value) is dropped with one notice on stderr and the other labels stay. If the file as a whole is damaged, or cannot be written, `show` and `ask` still give the page, print a warning, and show no labels.

## Where the results are

Pages are Markdown files in `pronis-research/var/review/wiki/`, one file per question, named after it. That directory is a git repository, so every run is a commit and a bad run can be undone.

The avatar does not read these pages back in later conversations yet; today the pages only count toward deciding whether a question is already covered.

Nothing moves a page into your Obsidian vault, and there is no Promote button yet. If a page is worth keeping as a note, copy it yourself.

## What leaves the machine

The model call stays local (or goes through the cloud fence like any other). The **search query and the page downloads do not**: they go straight to the search engine and to the sites it returns. Before a query leaves, anything in it that looks like a secret (a key, a token, a password) is redacted, and a URL carrying one is refused. Still, treat a research question like something typed into a search engine, because it is one. No spending cap applies to searches.

## Prospecting: research you did not ask for

The background prospecting jobs (events, news and the weekly web dig) belong to the prospects addon (prospects); they write to your vault and the Morning page, not to this wiki.

## Research and the coding lane

The coding lane uses the same machinery to learn before it acts. When a task needs something no installed skill covers, pronis-research reads the primary documentation the planner named and drafts a new skill from it. The draft is checked for leaked secrets, unsafe download-and-run lines and undeclared tool use, then staged: present on disk, but never used until you approve it. That approval, and the rest of the story, is in [the coding lane](../../../docs/coding-lane.md).

A skill can also be drafted from a research page: `pronis-research skill-draft --from-page <slug>` reads the (at most three) sources the page's claims quote, so what a run found feeds the draft. The draft is written by the reasoning model unless `--escalate none` keeps it on the local one.

## Settings

| What | Where | Default |
| --- | --- | --- |
| Pages read per run | the terminal's `--max-sources`, or the avatar's choice | 3, at most 12 |
| How places and sources are chosen | `PRONIS_RESEARCH_SELECTION`, `--selection`, the avatar's `selection` | `evidence` |
| Local score under which a place is skipped / over which the web is skipped | `PRONIS_RESEARCH_LOCAL_FLOOR`, `PRONIS_RESEARCH_LOCAL_STRONG` | 2.0 / 18.0 |
| Which model the calls name | the header's pick of a box's or friend's model, set as `PRONIS_RESEARCH_MODEL` | this computer's own model (`local`) |
| Longest wait for one model call | `PRONIS_RESEARCH_MODEL_TIMEOUT_S` (also sets the run's overall bound) | 240 seconds |
| Longest question | fixed | 500 characters |
| Which sites count as primary, secondary or tertiary, how old is old, how much two claims must overlap to be the same finding, which kinds are weak | `PRONIS_RESEARCH_SOURCE_RULES`, a TOML file whose rules come before the shipped table (`src/research/source_rules.toml` shows the format); it cannot add units yet, the unit table is read from the shipped file only | the shipped table: 5 years, 0.6, tertiary |
| Where the cockpit finds the CLI | `PRONIS_RESEARCH_CLI` environment variable | `research/.venv/bin/pronis-research` |

## Not covered yet

- A source's rating is a rule of thumb about its site, not a check of the page. A good article on a blog site rates tertiary, and a page on a site no rule knows is unrated. On a set of 25 real links labelled by hand, the shipped table rates about half and is right on about 8 in 10 of those; the rest come out unrated (the table is small on purpose, so extend it in your own file). No model judges the unknown sites yet, authors are not rated, and a retracted article is not noticed.
- No way to promote a page into the vault from the interface.
- Finished pages are not indexed into the knowledge store, so the avatar cannot recall them in conversation.
- One search backend. When it returns too little, SearXNG is the planned upgrade; it is not built.
- Re-checking old pages against their sources exists only as a cost estimate; nothing runs it.
- Indexing your Obsidian vault into the knowledge store is built but has never run on the real vault. That first run is yours, by hand (`pronis-research/README.md`, "vault wiring").

## Technical details

**The page.** The code lives in the `pronis-research` sidecar: `search.py` and `fetch.py` (the web), `synth.py` (the report), `wiki.py` (the page format and its rules), `plugin.py` (how the avatar starts a run) and `prospect.py` (the background job). The cockpit side is `surface/src/surface/research.py` and `surface/cockpit/research.js`. The developer's view of the same system is `pronis-research/docs/ARCHITECTURE.md`.

**Three ways to start a run.** Each page records who asked for it in its `asked_by` field.

**Where a run looks.** The cockpit is the only approver of the vault card through the engine's `always_ask_approvers`.
