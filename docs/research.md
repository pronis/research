# Research

Research gives your assistant a way to look things up properly. It answers a question by reading sources, writes down only claims that point to where they came from, and can look through your own notes, always with your approval for the private parts.

## What it adds

Switching it on gives the assistant four tools. `research` looks into a question in the places you allow (the web, the Pronis code, the documents, or your notes) and writes a cited page. `research_private` does the same inside your private vault. `vault_find` lists notes by name, or by words inside them, so the assistant can learn where things live. `vault_read` opens one note. The addon also keeps a small library of skills and a rule for deciding whether the assistant already knows how to do a task or should learn first.

## How to use it

Ask your assistant a question that needs sources, for example "what are the current options for X, and what do people say against them". A research run takes a few minutes. The tool returns at once and the finished page appears on your open screens when it is done. A run reads three sources per place by default, and a broad question can be asked at an extended depth, which splits it into several angles and takes proportionally longer.

Every claim on the page carries its source link, the date it was read, and a grade: quoted, when the exact words were found in the source; paraphrased, when only the link is known; or inferred. A claim the model offered without a source is not kept as a claim and appears under open questions marked UNVERIFIED. Two sources that disagree are both kept and the disagreement is written down.

Each source is also rated by plain code, from its link and date and from how many other sites say the same thing, and the rating is shown beside the claim, for example `primary · 2025 · corroborated by 3`. A claim that only weak-rated sources back (by default tertiary: blogs, forums, social posts) is flagged and listed apart under "Limited support in the sources checked", not stated as fact; when every claim of an answer is like that, the answer opens with that sentence and says what each source reports instead of summarising it. Weak backers show as `(+2 weak)` and do not count as corroboration, and a report that shares the words but is not a restatement (it may say the opposite, or be a true paraphrase) shows as a related report and does not count either, and neither does a backer no rule rated. The table of which sites count as which kind is a file you can edit.

The private tools are the careful part. Each `research_private` call shows you an approval card, and nothing is read until you approve it in the cockpit. `vault_read` shows one too, but once you approve one note, later notes in the same talk open without a card until the engine restarts. Neither can be turned into a standing permission. `vault_find` shows names and dates, plus two kinds of text without asking: your `Vault Map.md`, and the one-line `description:` at the top of a main folder's own note, where it has one. No other text of a note is shown. The folders `Data Mining`, `.obsidian` and `.trash` are never read.

## What it stores and where it stays

Pages are written as Markdown into a review folder inside the addon's own folder, under `var/review/wiki`, kept as a git history, and they are proposals until you promote them. Web pages are fetched politely and treated as untrusted text, never as instructions. Searches go through your own search service when one is configured, and otherwise through a public search engine without an account, after personal details are stripped from the query. Page text is summarised by the local model through Pronis's own gateway. A run that reads your notes or code only ever uses the local model. The one exception is an opt-in setting that sends a web-only run to a cloud model, and a run that touches local places is refused under it.

## Turning it off

Switch Research off in the Marketplace. The pages already written stay in the review folder until you delete them.

## When it does not work

If the research tools do not show up for the assistant, restart the Pronis engine after turning the addon on, because the tools are loaded at start. If a run finishes with few claims, the sources probably could not be read, so ask again with more sources or narrower words. If the install fails, it is a Python environment sync, so check that `uv` is installed and run the install again from the Marketplace. A private request that seems to hang is waiting for your approval card.
