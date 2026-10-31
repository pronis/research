"""Stage 1 reading: fetch a page and extract its main text, locally.

Fetching is polite — a timeout on every request, a minimum interval between
requests to the same host — and every page is stamped EXTERNAL at entry.
"""

from __future__ import annotations

import ipaddress
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlparse

from .fence import url_leaks
from .polite import RateLimiter
from .taint import TAINT

DEFAULT_TIMEOUT = 10.0
DEFAULT_MIN_INTERVAL = 2.0
MAX_BYTES = 2_000_000
# Off in production; the tests turn it on because their fake server is on loopback.
ALLOW_LOOPBACK = False
USER_AGENT = "hai-research/0.1 (+local research stack; polite fetch)"

_default_limiter = RateLimiter(DEFAULT_MIN_INTERVAL)


class FetchError(Exception):
    """The page could not be fetched or read."""


def _check_public(url: str) -> None:
    """Refuse a non-http(s) scheme or a host that resolves to a non-public address.

    shortcut: the name is resolved here and again by urlopen, so a DNS answer that
    changes between the two gets through; upgrade by connecting to the checked address.
    """
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise FetchError(f"refusing {parts.netloc or parts.scheme}: only http or https are read")
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port)
    except OSError as exc:
        raise FetchError(f"could not resolve {parts.netloc}: {exc}") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if ALLOW_LOOPBACK and ip.is_loopback:
            continue
        # `is_global`, not a list of bad ranges: Tailscale's 100.64.0.0/10 is neither
        # private nor global to Python, and a page URL must not reach the owner's tailnet.
        if not ip.is_global:
            raise FetchError(
                f"refusing to fetch {parts.netloc}: it resolves to a non-public address"
            )


class _PublicRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_public(urllib.parse.urljoin(req.full_url, newurl))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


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
    _check_public(url)
    limiter = limiter if limiter is not None else _default_limiter
    limiter.wait(urlparse(url).netloc)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        opener = urllib.request.build_opener(_PublicRedirects)
        with opener.open(request, timeout=timeout) as response:
            html = response.read(MAX_BYTES)
    except (urllib.error.URLError, OSError) as exc:
        raise FetchError(f"could not fetch {url}: {exc}") from exc
    # Imported here, not at the top: it costs a second to import, and every
    # CLI call (`list`, `show`, which the cockpit runs on each load) imports this module.
    import trafilatura

    text = trafilatura.extract(html)
    if not text:
        raise FetchError(f"no extractable content at {url}")
    return FetchedPage(url=url, text=text, fetched_at=datetime.now(UTC).isoformat())
