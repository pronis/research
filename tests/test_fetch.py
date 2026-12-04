"""fetch_page against an in-process fake HTTP server — no live web."""

from __future__ import annotations

import time
from http.server import BaseHTTPRequestHandler

import pytest

from pronis_research.fetch import FetchError, fetch_page
from pronis_research.polite import RateLimiter
from pronis_research.taint import TAINT

ARTICLE_HTML = b"""<html><head><title>Test article</title></head>
<body><article><h1>Test article</h1>
<p>Locally served research content for the fetch stage, padded so
trafilatura's boilerplate filter keeps it in the extracted text.</p>
<p>A second paragraph gives the extractor enough signal to treat this
as the main content of the page rather than noise around it.</p>
</article></body></html>"""


class ArticleHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(ARTICLE_HTML)

    def log_message(self, *args):
        pass


class SlowHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        time.sleep(1.0)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"<html><body><p>too slow to matter</p></body></html>")

    def log_message(self, *args):
        pass


def test_fetch_page_extracts_text_and_stamps_external(make_server):
    with make_server(ArticleHandler) as base_url:
        page = fetch_page(f"{base_url}/article", limiter=RateLimiter(0))
    assert "research content" in page.text
    assert page.taint == TAINT == "EXTERNAL"
    assert page.url == f"{base_url}/article"
    assert page.fetched_at


def test_fetch_page_times_out_politely(make_server):
    with make_server(SlowHandler) as base_url, pytest.raises(FetchError):
        fetch_page(f"{base_url}/slow", timeout=0.2, limiter=RateLimiter(0))


def test_fetch_page_rate_limits_same_host(make_server):
    with make_server(ArticleHandler) as base_url:
        limiter = RateLimiter(0.3)
        fetch_page(f"{base_url}/one", limiter=limiter)
        start = time.monotonic()
        fetch_page(f"{base_url}/two", limiter=limiter)
        elapsed = time.monotonic() - start
    assert elapsed >= 0.25


@pytest.mark.parametrize("url", ["file:///etc/hostname", "ftp://example.org/x"])
def test_fetch_page_refuses_a_scheme_other_than_http(url):
    with pytest.raises(FetchError, match="http or https"):
        fetch_page(url, limiter=RateLimiter(0))


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:9/x",
        "http://169.254.169.254/latest/meta-data",
        "http://10.0.0.5/x",
        "http://192.168.1.1/x",
        "http://[::1]/x",
        "http://100.64.0.1/x",  # Tailscale CGNAT: neither private nor global to Python
    ],
)
def test_fetch_page_refuses_loopback_link_local_and_private_hosts(url, monkeypatch):
    monkeypatch.setattr("pronis_research.fetch.ALLOW_LOOPBACK", False)
    with pytest.raises(FetchError, match="non-public"):
        fetch_page(url, limiter=RateLimiter(0))


class RedirectToMetadata(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(302)
        self.send_header("Location", "http://169.254.169.254/latest/meta-data")
        self.end_headers()

    def log_message(self, *args):
        pass


def test_fetch_page_rechecks_every_redirect_hop(make_server):
    with make_server(RedirectToMetadata) as base_url, pytest.raises(FetchError, match="non-public"):
        fetch_page(f"{base_url}/go", limiter=RateLimiter(0))


class BigHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.end_headers()
        try:
            self.wfile.write(b"x" * 3_000_000)
        except OSError:
            pass  # the reader stopped at its cap

    def log_message(self, *args):
        pass


def test_fetch_page_reads_at_most_two_million_bytes(make_server, monkeypatch):
    import trafilatura

    seen = []
    monkeypatch.setattr(trafilatura, "extract", lambda html: seen.append(len(html)) or "text")
    with make_server(BigHandler) as base_url:
        fetch_page(f"{base_url}/big", limiter=RateLimiter(0))
    assert seen == [2_000_000]


def test_fetch_page_percent_encodes_a_non_ascii_url(make_server):
    # A search result can carry a raw en dash in its path; http.client writes the
    # request line in ASCII, so unencoded it raised UnicodeEncodeError and ended the run.
    seen = []

    class RecordingHandler(ArticleHandler):
        def do_GET(self):  # noqa: N802
            seen.append(self.path)
            super().do_GET()

    with make_server(RecordingHandler) as base_url:
        page = fetch_page(f"{base_url}/Bosnia–Herzegovina?q=é", limiter=RateLimiter(0))
    assert seen == ["/Bosnia%E2%80%93Herzegovina?q=%C3%A9"]
    assert "research content" in page.text
