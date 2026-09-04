"""Wiki pages into OpenJarvis's KnowledgeStore, with the anti-collapse rules on the index.

Rows carry provenance ``research:<topic>`` and a provenance tier. Ranking puts
the ``source`` tier above the ``wiki`` tier so a page never outranks its own
evidence, and a retrieval that will feed another wiki page never returns an
``inferred`` claim — the one narrow cut that breaks the self-consuming loop.
Both live here in code, not in a prompt.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from openjarvis.connectors.store import KnowledgeStore
from openjarvis.tools.storage._stubs import RetrievalResult

from .taint import TAINT
from .wiki import INFERRED, Page

TIER_SOURCE = "source"
TIER_WIKI = "wiki"
_TIER_RANK = {TIER_SOURCE: 0, TIER_WIKI: 1}
_WORD = re.compile(r"\w+")


def provenance(topic: str) -> str:
    return f"research:{topic}"


def _fts_query(text: str) -> str:
    return " ".join(_WORD.findall(text))


def _already_indexed(store: KnowledgeStore, content: str, source: str) -> bool:
    """Search before writing: an identical chunk under the same provenance is a dupe."""
    query = _fts_query(content)
    if not query:
        return False
    return any(r.content == content for r in store.retrieve(query, top_k=5, source=source))


def index_source(
    store: KnowledgeStore, topic: str, *, url: str, text: str, retrieved_at: str, title: str = ""
) -> str | None:
    """A fetched page's text is the primary evidence; it outranks every page built on it."""
    source = provenance(topic)
    if _already_indexed(store, text, source):
        return None
    return store.store(
        text,
        source=source,
        source_id=hashlib.sha1(f"{url}\n{text}".encode()).hexdigest()[:16],
        doc_type="source",
        title=title,
        url=url,
        timestamp=retrieved_at,
        metadata={"tier": TIER_SOURCE, "taint": TAINT},
    )


def index_page(store: KnowledgeStore, page: Page, topic: str) -> int:
    """Current claims become rows; superseded ones leave the index (the page keeps them)."""
    source = provenance(topic)
    for old in page.history:
        store.delete(old.claim.id)
    written = 0
    for claim in page.claims:
        if _already_indexed(store, claim.text, source):
            continue
        store.store(
            claim.text,
            source=source,
            source_id=claim.id,
            doc_id=claim.id,
            doc_type="wiki_claim",
            title=page.title,
            url=claim.source_url,
            timestamp=claim.retrieved_at,
            metadata={
                "tier": TIER_WIKI,
                "grade": claim.grade,
                "status": claim.status,
                "page": page.slug,
                "key": claim.key,
                "taint": TAINT,
            },
        )
        written += 1
    return written


def _rank(result: RetrievalResult) -> tuple[int, float]:
    meta: dict[str, Any] = result.metadata
    return (_TIER_RANK.get(meta.get("tier", TIER_WIKI), len(_TIER_RANK)), -result.score)


def retrieve(
    store: KnowledgeStore,
    query: str,
    *,
    top_k: int = 5,
    for_wiki_generation: bool = False,
    **filters: Any,
) -> list[RetrievalResult]:
    """BM25 from the store, then tier before score; inferred rows cut when a page will be built."""
    results = store.retrieve(_fts_query(query), top_k=top_k * 4, **filters)
    if for_wiki_generation:
        results = [r for r in results if r.metadata.get("grade") != INFERRED]
    return sorted(results, key=_rank)[:top_k]
