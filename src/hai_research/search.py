"""Stage 1 search: query the web via ddgs — no API key, no new service.

SearXNG is the documented upgrade for engine diversity (Fabric Spec 5); this
stays on ddgs's own engine rotation until that lands. ``search_fn`` is the
seam that upgrade plugs into, and the one tests use to stay off the live web.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ddgs import DDGS

from .fence import redact_outbound
from .polite import RateLimiter
from .taint import TAINT

DEFAULT_MAX_RESULTS = 10
DEFAULT_TIMEOUT = 10
DEFAULT_MIN_INTERVAL = 1.0

_default_limiter = RateLimiter(DEFAULT_MIN_INTERVAL)

SearchFn = Callable[..., list[dict[str, Any]]]


class SearchError(Exception):
    """The query was invalid or the search backend failed."""


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str
    snippet: str
    taint: str = TAINT


def _ddgs_text(query: str, *, max_results: int, timeout: int) -> list[dict[str, Any]]:
    return DDGS(timeout=timeout).text(query, max_results=max_results)


def web_search(
    query: str,
    *,
    max_results: int = DEFAULT_MAX_RESULTS,
    timeout: int = DEFAULT_TIMEOUT,
    limiter: RateLimiter | None = None,
    search_fn: SearchFn = _ddgs_text,
) -> list[SearchResult]:
    if not query or not query.strip():
        raise SearchError("query must not be empty")
    # The query is content — the model may have composed it out of the vault or a
    # transcript — and ddgs is a cloud upstream nothing else fences (see fence.py).
    query, _ = redact_outbound(query)
    limiter = limiter if limiter is not None else _default_limiter
    limiter.wait("ddgs")
    try:
        raw = search_fn(query, max_results=max_results, timeout=timeout)
    except Exception as exc:
        raise SearchError(f"search failed: {exc}") from exc
    return [
        SearchResult(title=r.get("title", ""), url=r.get("href", ""), snippet=r.get("body", ""))
        for r in raw
    ]
