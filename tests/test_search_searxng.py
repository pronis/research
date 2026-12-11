"""SearXNG first, ddgs as the fallback — an in-process fake SearXNG, a fake ddgs; no live web."""

from __future__ import annotations

import json
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler

import pytest

from research import search
from research.polite import RateLimiter
from research.search import SearchError, web_search
from research.taint import TAINT

ANSWER = {
    "results": [
        {"title": "First", "url": "http://example.test/a", "content": "alpha", "engine": "x"},
        {"title": "No url", "content": "dropped"},
        {"title": "Second", "url": "http://example.test/b", "content": "beta"},
        {"title": "Third", "url": "http://example.test/c", "content": "gamma"},
    ]
}
DDGS = [{"title": "Fallback", "href": "http://ddgs.test/z", "body": "from ddgs"}]


def _handler(status=200, body=None, delay=0.0, seen=None):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if seen is not None:
                seen.append(urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query))
            time.sleep(delay)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(ANSWER if body is None else body).encode())

        def log_message(self, *args):
            pass

    return Handler


@pytest.fixture
def ddgs(monkeypatch):
    """A fake ddgs standing in for `_ddgs_text`; records the queries it receives."""
    queries: list[str] = []

    def fake(query, *, max_results, timeout):
        queries.append(query)
        return DDGS

    monkeypatch.setattr(search, "_ddgs_text", fake)
    return queries


def _search(base_url, query="pronis", **kw):
    return web_search(query, limiter=RateLimiter(0), searxng_url=base_url, **kw)


def test_searxng_results_have_the_ddgs_shape_and_external_taint(make_server, ddgs):
    seen: list = []
    with make_server(_handler(seen=seen)) as url:
        results = _search(url, max_results=2)
    assert [(r.title, r.url, r.snippet) for r in results] == [
        ("First", "http://example.test/a", "alpha"),
        ("Second", "http://example.test/b", "beta"),
    ]
    assert all(r.taint == TAINT for r in results)
    assert seen == [{"q": ["pronis"], "format": ["json"]}]
    assert ddgs == []


@pytest.mark.parametrize(
    "handler",
    [
        _handler(status=500),
        _handler(body={"results": []}),
        _handler(body={"unexpected": 1}),
        _handler(delay=1.5),
    ],
    ids=["http-error", "empty", "bad-shape", "timeout"],
)
def test_falls_back_to_ddgs(make_server, ddgs, handler):
    with make_server(handler) as url:
        results = _search(url, timeout=1)
    assert [r.url for r in results] == ["http://ddgs.test/z"]
    assert ddgs == ["pronis"]


def test_falls_back_when_nothing_listens(ddgs):
    assert [r.url for r in _search("http://127.0.0.1:1")] == ["http://ddgs.test/z"]


def test_a_non_http_url_is_not_requested(ddgs):
    assert [r.url for r in _search("file:///etc/passwd")] == ["http://ddgs.test/z"]


def test_unset_url_is_ddgs_only(monkeypatch, ddgs):
    monkeypatch.delenv(search.SEARXNG_URL_ENV, raising=False)
    monkeypatch.delenv("PRONIS_RESEARCH_SEARXNG_URL", raising=False)
    assert [r.url for r in _search(None)] == ["http://ddgs.test/z"]


def test_url_comes_from_the_environment(monkeypatch, make_server, ddgs):
    with make_server(_handler()) as url:
        monkeypatch.setenv(search.SEARXNG_URL_ENV, url)
        results = _search(None)
    assert results[0].title == "First"
    assert ddgs == []


def test_an_injected_search_fn_bypasses_searxng(make_server):
    seen: list = []
    with make_server(_handler(seen=seen)) as url:
        got = _search(url, search_fn=lambda q, **k: DDGS)
    assert [r.url for r in got] == ["http://ddgs.test/z"]
    assert seen == []


def test_both_upstreams_fail(make_server, monkeypatch):
    def boom(query, *, max_results, timeout):
        raise RuntimeError("ddgs down")

    monkeypatch.setattr(search, "_ddgs_text", boom)
    with make_server(_handler(status=500)) as url, pytest.raises(SearchError, match="ddgs down"):
        _search(url)


QUERY = "mail alice@example.org about key sk-ant-abcdefghijklmnopqrst"


def test_the_fence_redacts_the_query_sent_to_searxng(make_server, ddgs):
    seen: list = []
    with make_server(_handler(seen=seen)) as url:
        _search(url, query=QUERY)
    sent = seen[0]["q"][0]
    assert "[redacted:email]" in sent and "[redacted:anthropic-key]" in sent
    assert "alice@example.org" not in sent and "sk-ant" not in sent


def test_the_fence_redacts_the_query_on_the_fallback_too(make_server, ddgs):
    with make_server(_handler(status=500)) as url:
        _search(url, query=QUERY)
    assert "alice@example.org" not in ddgs[0] and "[redacted:email]" in ddgs[0]


def test_searxng_has_its_own_limiter_key(make_server, ddgs):
    keys: list[str] = []

    class Spy(RateLimiter):
        def wait(self, key):
            keys.append(key)

    with make_server(_handler(status=500)) as url:
        web_search("q", limiter=Spy(0), searxng_url=url)
    assert keys == ["searxng", "ddgs"]
