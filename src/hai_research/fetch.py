"""Stage 1 reading: fetch a page and extract its main text, locally.

Fetching is polite — a timeout on every request, a minimum interval between
requests to the same host — and every page is stamped EXTERNAL at entry.
"""

from __future__ import annotations

import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlparse

from .fence import url_leaks
from .polite import RateLimiter
from .taint import TAINT

DEFAULT_TIMEOUT = 10.0
DEFAULT_MIN_INTERVAL = 2.0
USER_AGENT = "hai-research/0.1 (+local research stack; polite fetch)"

_default_limiter = RateLimiter(DEFAULT_MIN_INTERVAL)


class FetchError(Exception):
    """The page could not be fetched or read."""


@dataclass(frozen=True)
class FetchedPage:
    url: str
    text: str
    fetched_at: str
    taint: str = TAINT


def fetch_page(
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    limiter: RateLimiter | None = None,
) -> FetchedPage:
    leaks = url_leaks(url)
    if leaks:
        # The host, never the URL: the error must not echo what the fence caught.
        raise FetchError(
            f"refusing to fetch {urlparse(url).netloc}: the URL carries {', '.join(leaks)}"
        )
    limiter = limiter if limiter is not None else _default_limiter
    limiter.wait(urlparse(url).netloc)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            html = response.read()
    except (urllib.error.URLError, OSError) as exc:
        raise FetchError(f"could not fetch {url}: {exc}") from exc
    # Imported here, not at the top: it costs a second to import, and every
    # CLI call (`list`, `show`, which the cockpit runs on each load) imports this module.
    import trafilatura

    text = trafilatura.extract(html)
    if not text:
        raise FetchError(f"no extractable content at {url}")
    return FetchedPage(url=url, text=text, fetched_at=datetime.now(UTC).isoformat())
