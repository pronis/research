"""fetch_page against an in-process fake HTTP server — no live web."""

from __future__ import annotations

import time
from http.server import BaseHTTPRequestHandler

import pytest

from hai_research.fetch import FetchError, fetch_page
from hai_research.polite import RateLimiter
from hai_research.taint import TAINT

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
