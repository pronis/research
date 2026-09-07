"""Stage 3 end to end: one scripted question, a fake web and a fake model.

Nothing here reaches the live web or a real model: search is the ``search_fn``
seam, the pages come off an in-process HTTP server, and the model is a scripted
reply through the same ``chat`` seam ``proxy_chat`` occupies at :18701.
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler

import pytest

from hai_research.panel import custom_event, validate
from hai_research.polite import RateLimiter
from hai_research.synth import SynthError, research
from hai_research.wiki import PARAPHRASED, QUOTED, Wiki

QUESTION = "what replaced flake8 and isort in python linting"

PAGES = {
    "/ruff": b"""<html><body><article><h1>Ruff</h1>
<p>Ruff is a Python linter and formatter written in Rust that replaces flake8,
isort and a long tail of plugins with a single binary.</p>
<p>Its rule set is a superset of flake8's defaults, so a project migrating keeps
the checks it already had while dropping several dependencies.</p>
</article></body></html>""",
    "/isort": b"""<html><body><article><h1>Import sorting</h1>
<p>Import sorting used to be a separate pass over the codebase, run by isort
before or after the linter, with its own configuration file to keep in step.</p>
<p>Folding that pass into the linter removes the ordering problem entirely, and
is why the combined tools took over so quickly across the ecosystem.</p>
</article></body></html>""",
    "/broken": b"",
}

REPLY = json.dumps(
    {
        "digest": "Ruff, one Rust binary, took over the jobs flake8 and isort did separately.",
        "links": ["Python Tooling", "Linting"],
        "claims": [
            {
                "text": "Ruff is a Python linter and formatter written in Rust.",
                "source": 1,
                "quote": "written in Rust",
                "key": "what-it-is",
                "confidence": 0.9,
            },
            {
                "text": "Folding import sorting into the linter removes the ordering problem.",
                "source": 2,
                "quote": None,
                "key": "why-it-won",
                "confidence": 0.62,
            },
            {
                "text": "Every large Python project has migrated to it by now.",
                "source": None,
                "key": "adoption",
                "confidence": 0.95,
            },
        ],
    }
)


class WebHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = PAGES.get(self.path)
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body or b"")

    def log_message(self, *args):
        pass


def scripted_search(base_url):
    def search_fn(query, **kwargs):
        assert query == QUESTION
        return [
            {"title": "Ruff", "href": f"{base_url}/ruff", "body": "one binary"},
            {"title": "Broken", "href": f"{base_url}/broken", "body": "no content"},
            {"title": "Imports", "href": f"{base_url}/isort", "body": "sorting"},
        ]

    return search_fn


def run(base_url, wiki, chat=lambda messages: REPLY):
    return research(
        QUESTION,
        wiki=wiki,
        slug="ruff",
        topics=["python", "tooling"],
        chat=chat,
        search_kwargs={"search_fn": scripted_search(base_url), "limiter": RateLimiter(0)},
        limiter=RateLimiter(0),
        on="2026-09-04",
    )


def test_a_question_becomes_a_cited_page_and_a_valid_panel(make_server, tmp_path):
    wiki = Wiki(tmp_path / "review")
    with make_server(WebHandler) as base_url:
        result = run(base_url, wiki)

    page = result.page
    assert [c.grade for c in page.claims] == [QUOTED, PARAPHRASED]
    assert all(c.source_url for c in page.claims), "the page carries cited claims only"
    assert page.claims[0].source_url == f"{base_url}/ruff"
    assert page.claims[1].source_url == f"{base_url}/isort"
    assert page.links == ["Python Tooling", "Linting"]

    # The uncited claim is marked, never silently kept and never a page claim.
    assert result.unverified == ["Every large Python project has migrated to it by now."]
    assert page.questions == [
        "UNVERIFIED: Every large Python project has migrated to it by now. "
        "— no fetched source supports this; verify or drop it."
    ]

    # Confidence rides back as an annotation; the page on disk has no number.
    assert set(result.confidence.values()) == {0.9, 0.62}
    assert "confidence" not in wiki.path("ruff").read_text()

    event = custom_event(page, confidence=result.confidence)
    assert event["name"] == "a2ui.panel"
    assert validate(event["value"]) == []
    payload = json.dumps(event)
    assert "conf 0.90" in payload and "UNVERIFIED" in payload


def test_the_page_round_trips_through_the_wiki_it_was_saved_to(make_server, tmp_path):
    wiki = Wiki(tmp_path / "review")
    with make_server(WebHandler) as base_url:
        run(base_url, wiki)
    reloaded = wiki.load("ruff")
    assert reloaded.title == QUESTION
    assert reloaded.topics == ["python", "tooling"]
    assert [c.text for c in reloaded.claims] == [
        "Ruff is a Python linter and formatter written in Rust.",
        "Folding import sorting into the linter removes the ordering problem.",
    ]
    assert validate(custom_event(reloaded)["value"]) == []
    # Structurally sound: the only findings are the ones a one-page wiki always has.
    assert [(f.kind, f.detail) for f in wiki.lint(as_of="2026-09-04")] == [
        ("dead_link", "Python Tooling"),
        ("dead_link", "Linting"),
        ("orphan", ""),
    ]


def test_a_source_that_will_not_read_is_skipped_not_cited(make_server, tmp_path):
    with make_server(WebHandler) as base_url:
        result = run(base_url, Wiki(tmp_path / "review"))
    assert [s.url for s in result.sources] == [f"{base_url}/ruff", f"{base_url}/isort"]


def test_a_synthesis_the_sources_do_not_support_fails_loudly(make_server, tmp_path):
    uncited = json.dumps({"digest": "d", "links": ["Hub"],
                          "claims": [{"text": "made up", "source": None}]})
    with make_server(WebHandler) as base_url, pytest.raises(SynthError):
        run(base_url, Wiki(tmp_path / "review"), chat=lambda messages: uncited)


def test_a_repeat_question_does_not_readd_a_claim_that_only_differs_by_case_or_space(
    make_server, tmp_path
):
    # Same claim as REPLY's first one, but re-cased and padded — the exact
    # shape a re-run produces since the model never phrases things byte-identical.
    reply_again = json.dumps(
        {
            "digest": "d2",
            "links": ["Python Tooling", "Linting"],
            "claims": [
                {
                    "text": "  RUFF IS A PYTHON LINTER AND FORMATTER WRITTEN IN RUST.",
                    "source": 1,
                    "quote": "written in Rust",
                    "key": "what-it-is",
                    "confidence": 0.9,
                }
            ],
        }
    )
    wiki = Wiki(tmp_path / "review")
    with make_server(WebHandler) as base_url:
        run(base_url, wiki)
        second = run(base_url, wiki, chat=lambda messages: reply_again)
    assert second.page.claims == []


def test_the_model_sees_the_fetched_text_of_every_readable_source(make_server, tmp_path):
    seen: list[str] = []

    def chat(messages):
        seen.append(messages[-1]["content"])
        return REPLY

    with make_server(WebHandler) as base_url:
        run(base_url, Wiki(tmp_path / "review"), chat=chat)
    assert "written in Rust" in seen[0] and "ordering problem" in seen[0]
    assert "SOURCE 2" in seen[0] and "SOURCE 3" not in seen[0]
