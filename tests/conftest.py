"""An in-process HTTP server standing in for the web — no test ever calls out."""

from __future__ import annotations

import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


@contextmanager
def _fake_server(handler_cls: type[BaseHTTPRequestHandler]) -> Iterator[str]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)


@pytest.fixture
def make_server():
    return _fake_server


@pytest.fixture(autouse=True)
def research_runs_elsewhere(tmp_path, monkeypatch):
    """`cmd_ask` records every run for the cockpit's run ledger; no test writes the owner's."""
    from research import cli

    monkeypatch.setattr(cli, "RUNS", tmp_path / "research-runs.jsonl")


@pytest.fixture(autouse=True)
def runs_read_no_real_place(monkeypatch):
    """`evidence` with no `where` ranks the real code and docs trees; a test that is not
    about selection runs `fixed`, and a selection test names its selection itself."""
    monkeypatch.setenv("PRONIS_RESEARCH_SELECTION", "fixed")


@pytest.fixture(autouse=True)
def fetch_may_reach_the_fake_server(monkeypatch):
    """The fake server is on loopback, which `fetch_page` refuses by default."""
    from research import fetch

    monkeypatch.setattr(fetch, "ALLOW_LOOPBACK", True)


def strip_ratings(markdown: str) -> str:
    """Returned page text minus each claim's rating: the page file as written."""
    stripped = re.sub(
        r" · (?:(?:primary|secondary|tertiary|unrated|local) · [^·\n]+|unrated)(?= · \^c-)",
        "",
        markdown,
    )
    assert stripped != markdown, "no rating was on any claim line"
    return stripped
