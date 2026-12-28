"""Count how many stored claims get a SAME corroborator from another domain (counts only, no text).

What: reads the wiki pages of past research runs (one page per run, `var/review/wiki/*.md`),
re-rates every page's claims offline with `rate_claims` and the shipped rules, and prints
runs, claims, claims with at least one confident (SAME) corroborator on another domain, and
claims with only a RELATED one. Nothing is written; claim text is never printed.

Run, from the research repo's root: `uv run --no-sync python scripts/measure_corroboration.py
[WIKI_DIR] [--src DIR]`. WIKI_DIR defaults to `var/review/wiki`. `--src DIR` imports `research`
from DIR instead of this checkout, so the same script measures an older matcher
(`git archive <rev> src | tar -x -C TMP`, then `--src TMP/src`): that is how the before/after
figure is made.

Why: a source warning clears only when another site restates the claim, and the matcher only
accepts a confident restatement; the rate at which that happens decides whether the warning
can ever clear, so a matcher change is judged by it.

Taught (2026-12-28, 14 stored runs, 109 claims): 2 claims (1.8%) have a SAME corroborator
before and after the spelling normalisations, 2 more only a RELATED one; the wording fix moved
nothing on this sample. A page keeps one run's claims and not the duplicates a run merged into
`restated`, so a live run sees more: read the figure as a floor.
"""

from __future__ import annotations

import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    args = list(argv)
    if "--src" in args:
        i = args.index("--src")
        if i + 1 >= len(args):
            print("usage: measure_corroboration.py [WIKI_DIR] [--src DIR]", file=sys.stderr)
            return 2
        sys.path.insert(0, str(Path(args[i + 1]).resolve()))
        del args[i : i + 2]
    wiki = Path(args[0] if args else "var/review/wiki")
    from research.rating import load_rules, rate_claims
    from research.wiki import parse

    rules = load_rules()
    runs = claims = same = related = 0
    for path in sorted(wiki.glob("*.md")):
        page = parse(path.read_text(), path.stem)
        triples = [(c.id, c.text, c.source_url or "") for c in page.claims]
        if not triples:
            continue
        runs += 1
        for rating in rate_claims(triples, {}, rules).values():
            claims += 1
            same += bool(rating.corroborators)
            related += bool(not rating.corroborators and rating.related)
    print(f"runs={runs} claims={claims} same_corroborated={same} related_only={related}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
