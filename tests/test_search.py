"""web_search wraps an injected backend — an in-process fake HTTP server here,
ddgs in production. No test ever reaches the live web.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler

import pytest

from research.polite import RateLimiter
from research.search import SearchError, web_search
from research.taint import TAINT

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
            "pronis fabric",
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


# --- ddgs sometimes answers "No results found." for a query that works seconds later ----


class _Ddgs:
    """Stands in for `search._ddgs_text`: the scripted answers in order, then the last one."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = 0

    def __call__(self, query, **kwargs):
        self.calls += 1
        answer = self.answers[min(self.calls, len(self.answers)) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer


def _ddgs_only(monkeypatch, ddgs, tries=None):
    monkeypatch.setattr("research.search._ddgs_text", ddgs)
    monkeypatch.delenv("PRONIS_RESEARCH_SEARXNG_URL", raising=False)
    if tries is None:
        monkeypatch.delenv("PRONIS_RESEARCH_SEARCH_TRIES", raising=False)
    else:
        monkeypatch.setenv("PRONIS_RESEARCH_SEARCH_TRIES", tries)


def test_a_ddgs_that_fails_twice_then_answers_is_tried_three_times_with_growing_waits(
    monkeypatch, capsys
):
    ddgs = _Ddgs(Exception("No results found."), [], RESULTS)
    _ddgs_only(monkeypatch, ddgs)
    sleeps: list[float] = []
    found = web_search("q", limiter=RateLimiter(0), sleep=sleeps.append)
    assert [r.title for r in found] == ["First", "Second"]
    assert ddgs.calls == 3 and sleeps == [2.0, 4.0]
    assert capsys.readouterr().out == ""  # a retry prints nothing


def test_a_ddgs_that_always_fails_is_a_search_error_after_every_try(monkeypatch):
    ddgs = _Ddgs(Exception("No results found."))
    _ddgs_only(monkeypatch, ddgs)
    sleeps: list[float] = []
    with pytest.raises(SearchError, match="search failed: No results found."):
        web_search("q", limiter=RateLimiter(0), sleep=sleeps.append)
    assert ddgs.calls == 3 and sleeps == [2.0, 4.0]


def test_a_ddgs_that_always_answers_nothing_is_a_search_error_too(monkeypatch):
    ddgs = _Ddgs([])
    _ddgs_only(monkeypatch, ddgs, tries="2")
    with pytest.raises(SearchError, match="No results found"):
        web_search("q", limiter=RateLimiter(0), sleep=lambda s: None)
    assert ddgs.calls == 2


def test_one_try_means_one_call_and_no_wait(monkeypatch):
    ddgs = _Ddgs(Exception("boom"))
    _ddgs_only(monkeypatch, ddgs, tries="1")
    sleeps: list[float] = []
    with pytest.raises(SearchError):
        web_search("q", limiter=RateLimiter(0), sleep=sleeps.append)
    assert ddgs.calls == 1 and sleeps == []


@pytest.mark.parametrize("bad", ["abc", "0", "-2", "", "1.5"])
def test_a_bad_tries_setting_is_the_default_of_three(monkeypatch, bad):
    ddgs = _Ddgs(Exception("boom"))
    _ddgs_only(monkeypatch, ddgs, tries=bad)
    with pytest.raises(SearchError):
        web_search("q", limiter=RateLimiter(0), sleep=lambda s: None)
    assert ddgs.calls == 3
