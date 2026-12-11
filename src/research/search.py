"""Stage 1 search: the owner's SearXNG first, ddgs as the fallback.

When ``PRONIS_RESEARCH_SEARXNG_URL`` names a SearXNG (the one this box runs, shared
with the engine's ``web_search``), the query goes there; an HTTP error, a
timeout, an unreadable answer or no results falls back to ddgs (no API key).
Unset, it is ddgs alone. Both upstreams forward the query to public engines, so
both get the query after ``fence.redact_outbound``, each under its own rate-limit
key. ``search_fn`` replaces the whole chain: it is the seam tests use to stay off
the live web.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ddgs import DDGS

from .fence import redact_outbound
from .polite import RateLimiter
from .pronis_env import env
from .taint import TAINT

DEFAULT_MAX_RESULTS = 10
DEFAULT_TIMEOUT = 10
DEFAULT_MIN_INTERVAL = 1.0
SEARXNG_URL_ENV = "PRONIS_RESEARCH_SEARXNG_URL"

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


def _searxng_text(
    query: str, *, max_results: int, timeout: int, base_url: str
) -> list[dict[str, Any]]:
    """SearXNG's JSON answer in the shape ``_ddgs_text`` returns (title, href, body)."""
    if urllib.parse.urlsplit(base_url).scheme not in ("http", "https"):
        raise ValueError("SearXNG URL must be http or https")
    url = f"{base_url.rstrip('/')}/search?" + urllib.parse.urlencode(
        {"q": query, "format": "json"}
    )
    with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310
        data = json.loads(resp.read())
    return [
        {"title": r.get("title", ""), "href": r["url"], "body": r.get("content", "")}
        for r in data["results"]
        if r.get("url")
    ][:max_results]


def web_search(
    query: str,
    *,
    max_results: int = DEFAULT_MAX_RESULTS,
    timeout: int = DEFAULT_TIMEOUT,
    limiter: RateLimiter | None = None,
    search_fn: SearchFn | None = None,
    searxng_url: str | None = None,
) -> list[SearchResult]:
    if not query or not query.strip():
        raise SearchError("query must not be empty")
    # The query is content — the model may have composed it out of the vault or a
    # transcript — and both upstreams forward it to public engines (see fence.py).
    query, _ = redact_outbound(query)
    limiter = limiter if limiter is not None else _default_limiter
    raw: list[dict[str, Any]] = []
    if search_fn is None:
        base_url = searxng_url or env(SEARXNG_URL_ENV)
        if base_url:
            limiter.wait("searxng")
            try:
                raw = _searxng_text(query, max_results=max_results, timeout=timeout,
                                    base_url=base_url)
            except Exception:  # any failure of this upstream means ddgs
                raw = []
        search_fn = _ddgs_text
    if not raw:
        limiter.wait("ddgs")
        try:
            raw = search_fn(query, max_results=max_results, timeout=timeout)
        except Exception as exc:
            raise SearchError(f"search failed: {exc}") from exc
    return [
        SearchResult(title=r.get("title", ""), url=r.get("href", ""), snippet=r.get("body", ""))
        for r in raw
    ]
