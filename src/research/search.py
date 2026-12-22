"""Stage 1 search: the owner's SearXNG first, ddgs as the fallback.

When ``PRONIS_RESEARCH_SEARXNG_URL`` names a SearXNG (the one this box runs, shared
with the engine's ``web_search``), the query goes there; an HTTP error, a
timeout, an unreadable answer or no results falls back to ddgs (no API key).
Unset, it is ddgs alone. ddgs sometimes answers "No results found." for a query that returns
results seconds later, so its call is tried ``PRONIS_RESEARCH_SEARCH_TRIES`` times (default 3, a
wait of 2 s then 4 s between tries) before the search fails. Both upstreams forward the
query to public engines, so both get the query after ``fence.redact_outbound``, each under
its own rate-limit key. ``search_fn`` replaces the whole chain, and is tried once: it is the
seam tests use to stay off the live web.
"""

from __future__ import annotations

import json
import time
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
#: Tries in all for the ddgs call (exception or no results), read when called.
SEARCH_TRIES_ENV = "PRONIS_RESEARCH_SEARCH_TRIES"
DEFAULT_SEARCH_TRIES = 3
RETRY_WAIT_S = 2.0  # doubled after each failed try: 2 s, then 4 s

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


def _search_tries() -> int:
    """The setting as a whole number of at least 1; anything else is the default."""
    try:
        tries = int((env(SEARCH_TRIES_ENV) or "").strip())
    except ValueError:
        return DEFAULT_SEARCH_TRIES
    return tries if tries >= 1 else DEFAULT_SEARCH_TRIES


def web_search(
    query: str,
    *,
    max_results: int = DEFAULT_MAX_RESULTS,
    timeout: int = DEFAULT_TIMEOUT,
    limiter: RateLimiter | None = None,
    search_fn: SearchFn | None = None,
    searxng_url: str | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> list[SearchResult]:
    if not query or not query.strip():
        raise SearchError("query must not be empty")
    # The query is content — the model may have composed it out of the vault or a
    # transcript — and both upstreams forward it to public engines (see fence.py).
    query, _ = redact_outbound(query)
    limiter = limiter if limiter is not None else _default_limiter
    raw: list[dict[str, Any]] = []
    retry = search_fn is None  # only the ddgs call is retried; an injected backend is the seam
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
        tries = _search_tries() if retry else 1
        for attempt in range(1, tries + 1):
            limiter.wait("ddgs")
            try:
                raw = search_fn(query, max_results=max_results, timeout=timeout)
                failure = "No results found." if not raw and retry else ""
            except Exception as exc:
                raw, failure = [], str(exc)
                if not retry:
                    raise SearchError(f"search failed: {exc}") from exc
            if not failure:
                break
            if attempt == tries:
                raise SearchError(f"search failed: {failure}")
            sleep(RETRY_WAIT_S * 2 ** (attempt - 1))
    return [
        SearchResult(title=r.get("title", ""), url=r.get("href", ""), snippet=r.get("body", ""))
        for r in raw
    ]
