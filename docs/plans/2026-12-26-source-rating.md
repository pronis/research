# Source rating, version 1

Research already grades each claim by evidence (`quoted`, `paraphrased`, `inferred`: did the cited page say it). Nothing said whether the page is worth believing. A claim quoted from an anonymous blog and one quoted from a standard read the same. Version 1 rates each source and weighs claims by it. It is plain code over the link, the date and the other claims of the run; a model is not involved, so a rating is reproducible and its inputs are kept.

## What version 1 does

- **Kind of publisher**, from the host and the path, through `src/research/source_rules.toml`: primary (standards, papers, government, official and vendor documentation, a project's own repository), secondary (news, encyclopedias), tertiary (blogs, forums, social, aggregators). The first matching rule wins, so the file runs from specific to loose (a host rule before a path rule); a bad user rule stops the run naming the file and key. Government, `gouv.fr`, `service-public.fr`, `europa.eu` are primary; `*.edu` and `ac.uk` secondary; vendor blogs tertiary on purpose. A short suffix list in the same file keeps `alice.github.io` and `bob.github.io` as two sites (the full public-suffix list is the upgrade). a file named by `PRONIS_RESEARCH_SOURCE_RULES` has its rules tried first and can override the settings (`old_years`, `similar`, `weak_kinds`). A host no rule matches is `unrated`, and a non-web source (the owner's own files) is `local`; neither is weak.
- **Date**, from the link (`/2025/03/`, `-2025-03-16`) or a date in the first 800 characters of the fetched text that sits right after a publication cue (English or French: published, updated, posted, publié le, mis à jour). A year later than the run's own is refused. No date is `undated`, never guessed; older than `old_years` marks `(old)`. Fetch returns text only, so a publication date in page metadata is not seen.
- **Corroboration**: other claims of the run whose words overlap (Jaccard over words of four letters or more, threshold `similar`), plus the URLs the run dropped as exact restatements of a kept claim, counted once per site and never the claim's own site. Two claims that differ in a number, a version or a negation are never one finding. Only backers that are not weak count; weak ones show apart (`corroborated by 1 (+2 weak)`).
- **Weak claim**: the kinds of the claim's own source and all its supporters are all in `weak_kinds` (default tertiary). The presenter prompt marks it, code sorts it after every other claim whatever the model answered and appends it after the summary under "Weakly supported", the page gets one `WEAK[<claim id>]:` open question per claim (refreshed by a later run, dropped when no longer weak, never added for a duplicate or rejected claim), and the panel shows a badge.
- **Stored** beside the page in `.ratings/<slug>.json` (every source's raw inputs and the rule that decided, every claim's backers and label), merged across runs, written atomically under a file lock, committed with the page, loud on a corrupt file (`show` and `ask` warn and show no labels instead of crashing). The claim lines of the page file are unchanged, so the strict claim format and every reader stay as they were; the returned markdown (`ask`, `show`) and the panel carry the label.
- **Shown** as `kind · year · corroborated by N` (or `uncorroborated`, `undated`) in the `ask` and `show` output: the markdown, each claim's and each source's `rating` field, and a panel badge.

## What is deliberately not in version 1

- No model judgement for unrated hosts. The design is in place for it (a fixed list of kinds to pick from, cached per URL, checked by code), but it needs the held-out set below first.
- The guest and engine answer path (`plugin.lent_answer`, pinned against context's `guest_research.answer`) does not show ratings yet; changing it is a two-repo change.
- The rating is not written into the page file's claim lines.

## What comes next

1. **A larger held-out evaluation set.** Version 1 has 25 links from 9 stored runs (`tests/fixtures/source_labels.json`, labelled by hand before the classifier ran; 13 from four runs the rules were not written from). Score: 10 of 25 right overall (40%), 6 of 13 on the unseen runs (46%); when the table commits to a kind it is right 10 times in 12 (83%), but it leaves about half the links unrated, mostly vendor and commercial sites it has no rule for. The test pins these as floors. A few hundred links, split so rules are scored on links they were not written from, under each state research meets (search answering and walled), is the next step before the table or a model fallback is tuned.
2. **Per-author and per-site signals**: a named author's track record, a site's age, an `about` page, rather than a host table alone. A good post on a blog site is rated tertiary today.
3. **Retractions and corrections**: check a source against a retraction index and the page's own correction notes; mark a claim whose source was retracted.
4. **A small-model fallback for unrated hosts**, cached per URL, picked from the fixed kinds, with code rejecting any other answer, once item 1 can score it.
5. **Publication date from page metadata** (a `fetch` change), so an undated link is dated more often.
6. **The label in the page file**, and in the guest answer path.
