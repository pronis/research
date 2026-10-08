"""``hai-research``: a thin argparse shell over the pipeline that already exists.

This module writes no research logic of its own. `list` reads pages straight
off `wiki.Wiki`, `show` renders one through `panel.panel`, and `ask` is
`synth.research` plus the one thing it does not already do: committing the
page it wrote through `review.ReviewDir`, the same way `prospect.main` commits
its digests. Everything cited, graded and verified about a page is decided in
`synth.py` and `wiki.py`; this file only shapes what already exists into JSON.

The caller is a subprocess spawned by hai-surface's gateway (Spec 1), reading
whatever this process writes to stdout. That means two things nowhere else in
this repo has to care about: `--wiki` resolves against this file's own path,
never the working directory the gateway happened to start from, and every
subcommand prints exactly one JSON object and nothing else — a stray print, a
traceback, or a second line would all break the parser on the other end. A
failure is therefore never allowed to reach stdout as a traceback: it is
caught here and reported as ``{"error": "<message>"}`` instead, with exit
code 1, on stdout and stderr both.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .panel import panel
from .review import ReviewDir
from .synth import DEFAULT_MAX_SOURCES, MAX_SOURCES, ChatFn, proxy_chat, research
from .wiki import Wiki

# `hai-research/src/hai_research/cli.py` -> `hai-research`. Resolved from this
# file rather than `Path.cwd()` because the gateway that spawns this CLI runs
# from its own repo, not this one — a cwd-relative default would point at
# whatever directory the gateway happened to start in. `prospect.py`'s
# `var/wiki` default IS cwd-relative on purpose (it is run from inside this
# repo by hand or by cron); that is a different caller and stays as it is.
REPO_ROOT = Path(__file__).resolve().parents[2]
#: The wiki is a *kind* inside the review directory, not a directory beside it.
#: `ReviewDir.write(kind, relpath, ...)` lands a file at `<review root>/<kind>/
#: <relpath>`, so pointing the wiki at `<review root>/wiki` makes that path and
#: `Wiki.path(slug)` the same file — the page itself is what gets committed.
#: Rooting the wiki anywhere else commits a *copy* under a `wiki/` subdirectory
#: and leaves the real page untracked, which is a review history that does not
#: contain the thing being reviewed.
DEFAULT_WIKI = REPO_ROOT / "var" / "review" / "wiki"

MAX_QUESTION_CHARS = 500

#: One line per `ask` for the cockpit's run ledger (hai-surface `runs.py` names
#: this path): `running` when it starts, then `done` or `failed` under the same
#: id, and `parent` when a background job launched it (`HAI_RUN_PARENT`).
RUNS = Path.home() / ".local" / "state" / "hai" / "research" / "runs.jsonl"


def _record_run(row: dict[str, Any]) -> None:
    """Best effort: the ledger is a display, never a reason to fail the research."""
    try:
        RUNS.parent.mkdir(parents=True, exist_ok=True)
        with RUNS.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")
    except OSError as err:
        print(f"could not record the run in {RUNS}: {err}", file=sys.stderr)


def cmd_list(wiki: Wiki) -> dict[str, Any]:
    pages = [
        {
            "slug": page.slug,
            "title": page.title,
            "updated": page.updated,
            "status": page.status,
            "claims": len(page.claims),
            "questions": len(page.questions),
        }
        for page in (wiki.load(slug) for slug in wiki.slugs())
    ]
    pages.sort(key=lambda p: p["updated"], reverse=True)
    return {"pages": pages}


def cmd_show(wiki: Wiki, slug: str) -> dict[str, Any]:
    if slug not in wiki.slugs():
        raise ValueError(f"no such page: {slug!r}")
    page = wiki.load(slug)
    return {
        "slug": page.slug,
        "title": page.title,
        "updated": page.updated,
        "panel": panel(page),
        "markdown": wiki.path(slug).read_text(),
    }


def cmd_ask(
    wiki: Wiki,
    question: str,
    *,
    max_sources: int = DEFAULT_MAX_SOURCES,
    chat: ChatFn = proxy_chat,
    search_kwargs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run Stage 3 and commit the page it writes. ``chat``/``search_kwargs``

    are the same injection points `research()` already exposes — carried
    through unchanged so tests can drive this with the fake-web and
    scripted-model seams the rest of this repo's tests use, never a second
    set of fakes.
    """
    started = datetime.now(UTC)
    row = {
        "id": uuid.uuid4().hex[:12],
        "at": started.isoformat(),
        "status": "running",
        "question": question.strip()[:120],
        "parent": os.environ.get("HAI_RUN_PARENT"),
    }
    _record_run(row)
    status, sources = "failed", 0
    try:
        result = _ask(wiki, question, max_sources=max_sources, chat=chat,
                      search_kwargs=search_kwargs)
        status, sources = "done", len(result["sources"])
        return result
    finally:
        seconds = round((datetime.now(UTC) - started).total_seconds(), 1)
        _record_run({**row, "status": status, "seconds": seconds, "sources": sources})


def _ask(
    wiki: Wiki,
    question: str,
    *,
    max_sources: int,
    chat: ChatFn,
    search_kwargs: dict[str, Any] | None,
) -> dict[str, Any]:
    question = question.strip()
    if not question:
        raise ValueError("question must not be empty")
    if len(question) > MAX_QUESTION_CHARS:
        raise ValueError(f"question is over {MAX_QUESTION_CHARS} characters")
    result = research(
        question, wiki=wiki, max_sources=max_sources, chat=chat, search_kwargs=search_kwargs
    )
    slug = result.page.slug
    markdown = wiki.path(slug).read_text()
    # The same bytes `Wiki.save` just wrote, committed at the path it wrote them
    # to: `ReviewDir` rooted one level up with the wiki's own directory name as
    # the kind resolves to `Wiki.path(slug)` exactly. Writing them again is a
    # no-op the git add then picks up, and no second copy of the page exists.
    ReviewDir(wiki.root.parent).write(
        wiki.root.name, f"{slug}.md", markdown, note=f"ask: {question}"
    )
    return {
        "slug": slug,
        "title": result.page.title,
        "updated": result.page.updated,
        "panel": panel(result.page, confidence=result.confidence),
        "markdown": markdown,
        "sources": [source.url for source in result.sources],
        "unverified": result.unverified,
    }


def _build_parser() -> argparse.ArgumentParser:
    wiki_parent = argparse.ArgumentParser(add_help=False)
    wiki_parent.add_argument(
        "--wiki", type=Path, default=None, help=f"review directory (default: {DEFAULT_WIKI})"
    )

    parser = argparse.ArgumentParser(
        prog="hai-research", description="A CLI over the wiki this repo already builds."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", parents=[wiki_parent], help="every page, newest updated first")

    show = sub.add_parser("show", parents=[wiki_parent], help="one page, rendered as a panel")
    show.add_argument("slug")

    ask = sub.add_parser("ask", parents=[wiki_parent], help="research a question into the wiki")
    ask.add_argument("question")
    ask.add_argument(
        "--max-sources",
        type=int,
        default=DEFAULT_MAX_SOURCES,
        help=f"readable pages to build the report from, 1-{MAX_SOURCES}",
    )

    draft = sub.add_parser(
        "skill-draft", help="learn-first: draft a skill from primary docs into staged/"
    )
    draft.add_argument(
        "--root", type=Path, required=True, help="the skill root whose staged/ gets the draft"
    )
    draft.add_argument("--task", required=True, help="what the skill is for")
    draft.add_argument(
        "--doc", action="append", required=True, help="a primary doc URL; repeat for more"
    )

    return parser


def cmd_skill_draft(
    root: Path, task: str, docs: list[str], *, chat: ChatFn = proxy_chat
) -> dict[str, Any]:
    """The coding lane's learn-first (docs/coding-lane.md §2): a draft staged for trial,
    never activated. Its name and path are what the lane inlines."""
    # Imported here: they pull openjarvis's skills (half a second) into every
    # subcommand, and only this one uses them.
    from .learn import learn
    from .skills import Library

    staged = learn(task, docs, Library.for_staging(root), chat=chat)
    return {
        "name": staged.name,
        "path": str(staged.path / "SKILL.md"),
        "sources": [page.url for page in staged.sources],
    }


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    wiki_root = args.wiki if args.wiki is not None else DEFAULT_WIKI

    try:
        if args.command == "skill-draft":
            print(json.dumps(cmd_skill_draft(args.root, args.task, args.doc)))
            return 0
        wiki = Wiki(wiki_root)
        if args.command == "list":
            result = cmd_list(wiki)
        elif args.command == "show":
            result = cmd_show(wiki, args.slug)
        else:
            result = cmd_ask(wiki, args.question, max_sources=args.max_sources)
    except Exception as exc:  # noqa: BLE001 - the contract: any failure is
        # {"error": ...} on stdout, never a traceback; the gateway on the
        # other end of the pipe only ever parses one JSON object.
        message = str(exc)
        print(json.dumps({"error": message}))
        print(message, file=sys.stderr)
        return 1

    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
