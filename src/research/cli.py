"""``pronis-research``: a thin argparse shell over the pipeline that already exists.

This module writes no research logic of its own. `list` reads pages straight
off `wiki.Wiki`, `show` renders one through `panel.panel`, and `ask` is
`synth.research` plus the one thing it does not already do: committing the
page it wrote through `review.ReviewDir`. Everything cited, graded and
verified about a page is decided in `synth.py` and `wiki.py`; this file only
shapes what already exists into JSON.

The caller is a subprocess spawned by surface's gateway (Spec 1), reading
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
from collections.abc import Sequence
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any

from . import rating
from .panel import panel
from .pronis_env import env
from .review import ReviewDir
from .search import web_search
from .synth import (
    DEFAULT_MAX_SOURCES,
    DEFAULT_WHERE,
    DEPTHS,
    MAX_SOURCES,
    PLACES,
    RUN_TASK,
    SELECTIONS,
    ChatFn,
    proxy_chat,
    research,
    tokens_used,
)
from .wiki import PARAPHRASED, QUOTED, Wiki, parse, render

# `research/src/research/cli.py` -> `pronis-research`. Resolved from this
# file rather than `Path.cwd()` because the gateway that spawns this CLI runs
# from its own repo, not this one — a cwd-relative default would point at
# whatever directory the gateway happened to start in.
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
#: Docs a skill draft reads from a page: each is one 4000-character prompt block.
MAX_PAGE_DOCS = 3
DRAFT_ESCALATE = "reason"

#: One line per `ask` for the cockpit's run ledger (surface `runs.py` names
#: this path): `running` when it starts, then `done` or `failed` under the same
#: id, and `parent` when a background job launched it (`PRONIS_RUN_PARENT`). The
#: `running` line carries `pid` and `argv` (what `/proc` will show), so a run
#: killed before it closes reads as lost, not running forever.
RUNS = Path.home() / ".local" / "state" / "pronis" / "research" / "runs.jsonl"


def _record_run(row: dict[str, Any]) -> None:
    """Best effort: the ledger is a display, never a reason to fail the research."""
    try:
        RUNS.parent.mkdir(parents=True, exist_ok=True)
        with RUNS.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")
    except OSError as err:
        print(f"could not record the run in {RUNS}: {err}", file=sys.stderr)


def _labels(stored: dict[str, Any]) -> dict[str, str]:
    return {cid: c["label"] for cid, c in stored["claims"].items()}


def _warned(shown: dict[str, Any], warning: str | None) -> dict[str, Any]:
    """The page still shows without its ratings; the reader is told why, never left guessing."""
    if warning:
        print(warning, file=sys.stderr)
        shown["warning"] = warning
    return shown


def cmd_list(wiki: Wiki) -> dict[str, Any]:
    pages = [
        {
            "slug": page.slug,
            "title": page.title,
            "updated": page.updated,
            "status": page.status,
            "claims": len(page.claims),
            "questions": len(page.questions),
            "asked_by": page.asked_by,
            # The page's own day says nothing of the hour: a list mixed with timed rows
            # sorts on this.
            "modified": datetime.fromtimestamp(
                wiki.path(page.slug).stat().st_mtime, UTC
            ).isoformat(),
        }
        for page in (wiki.load(slug) for slug in wiki.slugs())
    ]
    pages.sort(key=lambda p: p["updated"], reverse=True)
    return {"pages": pages}


def cmd_show(wiki: Wiki, slug: str) -> dict[str, Any]:
    if slug not in wiki.slugs():
        raise ValueError(f"no such page: {slug!r}")
    page = wiki.load(slug)
    stored, warning = rating.load_or_warn(wiki.root, slug)
    shown = {
        "slug": page.slug,
        "title": page.title,
        "updated": page.updated,
        "panel": panel(page, ratings=_labels(stored)),
        "markdown": rating.annotate_markdown(wiki.path(slug).read_text(), stored),
    }
    return _warned(shown, warning)


def cmd_ask(
    wiki: Wiki | None,
    question: str,
    *,
    max_sources: int = DEFAULT_MAX_SOURCES,
    chat: ChatFn = proxy_chat,
    search_kwargs: dict[str, Any] | None = None,
    critic: bool = False,
    critic_chat: ChatFn | None = None,
    where: Sequence[str] | None = None,
    local_roots: dict[str, Path] | None = None,
    selection: str | None = None,
    depth: str | None = None,
    asked_by: str = "",
) -> dict[str, Any]:
    """Run Stage 3 and commit the page it writes. ``chat``/``search_kwargs``

    are the same injection points `research()` already exposes — carried
    through unchanged so tests can drive this with the fake-web and
    scripted-model seams the rest of this repo's tests use, never a second
    set of fakes.

    ``wiki=None`` is ``--no-save``: nothing is written or committed, and the run
    record keeps neither the question nor an argv holding it, because the asker
    may be a guest whose words belong to no ledger.
    """
    started = datetime.now(UTC)
    argv = sys.orig_argv if wiki is not None else [
        "<question>" if a.strip() == question.strip() else a for a in sys.orig_argv
    ]
    row = {
        "id": uuid.uuid4().hex[:12],
        "at": started.isoformat(),
        "status": "running",
        "question": question.strip()[:120] if wiki is not None else None,
        "parent": env("PRONIS_RUN_PARENT"),
        "pid": os.getpid(),
        "argv": argv,
    }
    _record_run(row)
    task = RUN_TASK.set(f"research-{row['id']}")
    status, sources, picked = "failed", 0, {}
    try:
        result = _ask(wiki, question, max_sources=max_sources, chat=chat,
                      search_kwargs=search_kwargs, critic=critic, critic_chat=critic_chat,
                      where=where, local_roots=local_roots, selection=selection, depth=depth,
                      asked_by=asked_by)
        status, sources = "done", len(result["sources"])
        picked = {k: result[k] for k in ("selection", "where", "skipped", "stopped", "depth")}
        return result
    finally:
        RUN_TASK.reset(task)
        seconds = round((datetime.now(UTC) - started).total_seconds(), 1)
        _record_run({**row, "status": status, "seconds": seconds, "sources": sources, **picked})


def _ask(
    wiki: Wiki | None,
    question: str,
    *,
    max_sources: int,
    chat: ChatFn,
    search_kwargs: dict[str, Any] | None,
    critic: bool,
    critic_chat: ChatFn | None,
    where: Sequence[str] | None,
    local_roots: dict[str, Path] | None,
    selection: str | None,
    depth: str | None,
    asked_by: str = "",
) -> dict[str, Any]:
    question = question.strip()
    if not question:
        raise ValueError("question must not be empty")
    if len(question) > MAX_QUESTION_CHARS:
        raise ValueError(f"question is over {MAX_QUESTION_CHARS} characters")
    result = research(
        question, wiki=wiki, max_sources=max_sources, chat=chat, search_kwargs=search_kwargs,
        critic=critic, critic_chat=critic_chat, where=where, local_roots=local_roots,
        selection=selection, depth=depth,
    )
    slug = result.page.slug
    # Only ever set, never cleared: a page the owner asked for stays his when an agent re-asks it.
    if asked_by and result.page.asked_by != asked_by:
        result.page.asked_by = asked_by
        if wiki is not None:
            wiki.save(result.page)
    markdown = render(result.page) if wiki is None else wiki.path(slug).read_text()
    stored = {
        "sources": {s.url: s.to_json() for s in result.source_ratings},
        "claims": {k: v.to_json() for k, v in result.claim_ratings.items()},
    }
    warning = None
    if wiki is not None:
        try:
            claims = result.claim_ratings.values()
            rating.save(wiki.root, slug, result.source_ratings, claims, result.settled)
            stored = rating.load(wiki.root, slug)
        except (rating.RatingsError, OSError) as exc:
            # The page is written already: a damaged or unwritable file never loses the answer.
            warning = f"ratings not saved: {exc}"
    # The same bytes `Wiki.save` just wrote, committed at the path it wrote them
    # to: `ReviewDir` rooted one level up with the wiki's own directory name as
    # the kind resolves to `Wiki.path(slug)` exactly. Writing them again is a
    # no-op the git add then picks up, and no second copy of the page exists.
    if wiki is not None:
        ReviewDir(wiki.root.parent).write(
            wiki.root.name,
            f"{slug}.md",
            markdown,
            note=f"ask: {question}",
            also=(f".ratings/{slug}.json",),
        )
    shown = {
        "slug": slug,
        "title": result.page.title,
        "updated": result.page.updated,
        "asked_by": result.page.asked_by,
        "modified": datetime.now(UTC).isoformat(),
        "panel": panel(result.page, confidence=result.confidence, ratings=_labels(stored)),
        "markdown": rating.annotate_markdown(markdown, stored),
        # For a caller that builds its own short answer and should not parse the markdown.
        "digest": result.page.digest,
        "claims": [
            {
                "text": c.text, "url": c.source_url, "quote": c.quote,
                "rating": stored["claims"].get(c.id, {}).get("label"),
                "weak": bool(stored["claims"].get(c.id, {}).get("weak")),
            }
            for c in result.page.claims
        ],
        "sources": [
            {
                "url": source.url, "authority": authority,
                "why": result.reasons.get(source.url, ""),
                "rating": stored["sources"].get(source.url),
            }
            for source, authority in zip(result.sources, result.authority, strict=True)
        ],
        "critic_error": result.critic_error,
        "unverified": result.unverified,
        "where": result.where,
        "place_errors": result.place_errors,
        "selection": result.selection,
        "skipped": result.skipped,
        "stopped": result.stopped,
        "depth": result.depth,
        "angles": result.angles,
        "dropped": result.dropped,
        "tokens": tokens_used(),
    }
    return _warned(shown, warning)


def _places(text: str) -> list[str]:
    places = [p.strip() for p in text.split(",") if p.strip()]
    unknown = [p for p in places if p not in PLACES]
    if not places or unknown:
        raise argparse.ArgumentTypeError(f"places are {','.join(PLACES)}, got {text!r}")
    return list(dict.fromkeys(places))


def _build_parser() -> argparse.ArgumentParser:
    wiki_parent = argparse.ArgumentParser(add_help=False)
    wiki_parent.add_argument(
        "--wiki", type=Path, default=None, help=f"review directory (default: {DEFAULT_WIKI})"
    )

    parser = argparse.ArgumentParser(
        prog="pronis-research", description="A CLI over the wiki this repo already builds."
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

    ask.add_argument(
        "--critic",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="a reasoning model ranks the search results for primary sources before any is read",
    )
    ask.add_argument(
        "--where",
        type=_places,
        default=None,
        help=f"comma-separated places to look, one pass each: {','.join(PLACES)}"
        f" (default {','.join(DEFAULT_WHERE)}; named places are never skipped)",
    )
    ask.add_argument(
        "--depth",
        choices=list(DEPTHS),
        default=None,
        help="normal: one pass per place. extended: split the question into angles and read"
        " the web once per angle, for broad questions"
        " (default: PRONIS_RESEARCH_DEPTH, else normal)",
    )
    ask.add_argument(
        "--asked-by",
        choices=["owner"],
        default="",
        help="mark the page as one the owner asked for himself (the cockpit sets this);"
        " a later run without it keeps the mark",
    )
    ask.add_argument(
        "--no-save",
        action="store_true",
        help="write and commit nothing and keep no question in the run record; the answer is"
        " only the JSON on stdout",
    )
    ask.add_argument(
        "--selection",
        choices=list(SELECTIONS),
        default=None,
        help="fixed: every place, every source up to --max-sources. evidence: skip places the"
        " question misses and stop a place after two sources with nothing new"
        " (default: PRONIS_RESEARCH_SELECTION, else evidence)",
    )

    search = sub.add_parser(
        "search",
        help="web search only, no model: SearXNG when PRONIS_RESEARCH_SEARXNG_URL is set, ddgs"
        " otherwise or when it fails (the guest door's fallback)",
    )
    search.add_argument("query")
    search.add_argument("--max-results", type=int, default=10, help="1-50")
    search.set_defaults(wiki=None)

    draft = sub.add_parser(
        "skill-draft",
        parents=[wiki_parent],
        help="learn-first: draft a skill from primary docs into staged/",
    )
    draft.add_argument(
        "--root", type=Path, required=True, help="the skill root whose staged/ gets the draft"
    )
    draft.add_argument("--task", required=True, help="what the skill is for")
    draft.add_argument(
        "--doc", action="append", default=[], help="a primary doc URL; repeat for more"
    )
    draft.add_argument(
        "--from-page",
        help="a wiki page (slug or path): its quoted sources (else paraphrased), at most 3",
    )
    draft.add_argument(
        "--escalate",
        default=DRAFT_ESCALATE,
        help="context purpose that drafts the skill; 'none' keeps the local model",
    )

    verdict = sub.add_parser(
        "verdict",
        parents=[wiki_parent],
        help="can / learn-first / escalate for a task, from observables only",
    )
    verdict.add_argument("--task", required=True, help="the task text")
    verdict.add_argument("--needs-tool", action="append", default=[], help="repeat for more")
    verdict.add_argument("--doc", action="append", default=[], help="a primary doc URL")
    verdict.add_argument("--allowed-tool", action="append", default=[], help="repeat for more")
    verdict.add_argument(
        "--exclude", action="append", default=[], help="a skill that failed this task"
    )
    verdict.add_argument("--json", action="store_true", help="accepted; output is always JSON")
    verdict.add_argument("--skills", type=Path, default=None, help="skill root (default: plugin's)")
    verdict.add_argument("--audit", type=Path, default=None, help="audit file (default: plugin's)")

    return parser


def cmd_verdict(args: argparse.Namespace, wiki_root: Path) -> dict[str, Any]:
    """`plugin.capability` plus the matched skill's file, so a dispatcher need not reload it."""
    # Imported here: plugin pulls openjarvis in, which `list` must not pay for.
    from .plugin import DEFAULT_AUDIT, DEFAULT_SKILLS, capability, record
    from .skills import Library

    skills = args.skills if args.skills is not None else DEFAULT_SKILLS
    decision = capability(
        args.task,
        skills_root=skills,
        wiki_root=wiki_root,
        allowed_tools=frozenset(args.allowed_tool),
        needs_tools=frozenset(args.needs_tool),
        docs=tuple(args.doc),
        exclude=frozenset(args.exclude),
    )
    if decision is None:
        raise ValueError(f"no skill library at {skills}")
    record(decision, path=args.audit if args.audit is not None else DEFAULT_AUDIT)
    out: dict[str, Any] = {
        "verdict": decision.verdict.value,
        "skill": decision.skill,
        "score": decision.score,
        "covered": decision.covered,
        "tools_missing": sorted(decision.tools_missing),
        "docs_supplied": decision.docs_supplied,
        "observables": decision.observables,
        "annotations": decision.annotations,
    }
    if decision.skill:
        library = Library.load(skills)
        manifest = library.active[decision.skill]
        out |= {
            "path": str(library.root / decision.skill / "SKILL.md"),
            "body": manifest.markdown_content,
            "required_capabilities": list(manifest.required_capabilities),
            "model": manifest.model or "",
            "tier": manifest.tier or "",
        }
    return out


def page_docs(wiki: Wiki, ref: str) -> list[str]:
    """The doc URLs a page's claims actually cite: quoted ones, else paraphrased."""
    path = Path(ref)
    if path.is_file():
        page = parse(path.read_text(), path.stem)
    elif ref in wiki.slugs():
        page = wiki.load(ref)
    else:
        raise ValueError(f"no such page: {ref!r}")
    for grade in (QUOTED, PARAPHRASED):
        urls = [c.source_url for c in page.claims if c.grade == grade and c.source_url]
        urls = list(dict.fromkeys(urls))
        if urls:
            return urls[:MAX_PAGE_DOCS]
    return []


def _draft_chat(escalate: str) -> ChatFn:
    return proxy_chat if escalate == "none" else partial(
        proxy_chat, escalate=escalate, escalate_reason="skill draft"
    )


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


def cmd_search(query: str, max_results: int) -> dict[str, Any]:
    if not 1 <= max_results <= 50:
        raise ValueError("--max-results must be 1 to 50")
    hits = web_search(query, max_results=max_results)
    return {"results": [{"title": h.title, "url": h.url, "snippet": h.snippet} for h in hits]}


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    wiki_root = args.wiki if args.wiki is not None else DEFAULT_WIKI

    try:
        if args.command == "skill-draft":
            docs = list(args.doc)
            if args.from_page:
                docs += page_docs(Wiki(wiki_root), args.from_page)
            if not docs:
                raise ValueError("no docs: pass --doc, or --from-page with a cited page")
            print(json.dumps(cmd_skill_draft(
                args.root, args.task, docs, chat=_draft_chat(args.escalate))))
            return 0
        if args.command == "search":
            print(json.dumps(cmd_search(args.query, args.max_results)))
            return 0
        if args.command == "verdict":
            print(json.dumps(cmd_verdict(args, wiki_root)))
            return 0
        # No Wiki object for a no-save ask: its constructor makes the directory.
        wiki = None if args.command == "ask" and args.no_save else Wiki(wiki_root)
        if args.command == "list":
            result = cmd_list(wiki)
        elif args.command == "show":
            result = cmd_show(wiki, args.slug)
        else:
            result = cmd_ask(
                wiki, args.question, max_sources=args.max_sources, critic=args.critic,
                where=args.where, selection=args.selection, depth=args.depth,
                asked_by=args.asked_by,
            )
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
