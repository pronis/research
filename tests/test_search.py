"""web_search wraps an injected backend — an in-process fake HTTP server here,
ddgs in production. No test ever reaches the live web.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler

import pytest

from pronis_research.polite import RateLimiter
from pronis_research.search import SearchError, web_search
from pronis_research.taint import TAINT

RESULTS = [
    {"title": "First", "href": "http://example.test/a", "body": "alpha snippet"},
    {"title": "Second", "href": "http://example.test/b", "body": "beta snippet"},
]


class SearchHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(RESULTS).encode("utf-8"))

    def log_message(self, *args):
        pass


class BrokenHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(500)
        self.end_headers()

    def log_message(self, *args):
        pass


def _http_backend(base_url):
    def backend(query, *, max_results, timeout):
        url = f"{base_url}/search?q={urllib.parse.quote(query)}"
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310
            data = json.loads(resp.read())
        return data[:max_results]

    return backend


def test_web_search_wraps_results_and_stamps_external(make_server):
    with make_server(SearchHandler) as base_url:
        results = web_search(
            "hai os fabric",
            limiter=RateLimiter(0),
            search_fn=_http_backend(base_url),
        )
    assert [r.url for r in results] == ["http://example.test/a", "http://example.test/b"]
    assert all(r.taint == TAINT for r in results)


def test_web_search_rejects_blank_query():
    with pytest.raises(SearchError):
        web_search("   ")


def test_web_search_wraps_backend_failure(make_server):
    with make_server(BrokenHandler) as base_url, pytest.raises(SearchError):
        web_search(
            "anything",
            limiter=RateLimiter(0),
            search_fn=_http_backend(base_url),
        )
