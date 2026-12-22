"""Stage 3 end to end: one scripted question, a fake web and a fake model.

Nothing here reaches the live web or a real model: search is the ``search_fn``
seam, the pages come off an in-process HTTP server, and the model is a scripted
reply through the same ``chat`` seam ``proxy_chat`` occupies at :18701.
"""

from __future__ import annotations

import json
import time
from contextlib import suppress
from functools import partial
from http.server import BaseHTTPRequestHandler

import pytest

from research.panel import custom_event, validate
from research.polite import RateLimiter
from research.synth import (
    HUB_LINK,
    PRESENT_PROMPT,
    PRESENT_PROMPT_ONE_PLACE,
    SynthError,
    proxy_chat,
    research,
)
from research.wiki import PARAPHRASED, QUOTED, Page, Wiki

PRESENTERS = (PRESENT_PROMPT, PRESENT_PROMPT_ONE_PLACE)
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

RUFF_CLAIM = "Ruff is a Python linter and formatter written in Rust."
ISORT_CLAIM = "Folding import sorting into the linter removes the ordering problem."

# The report is written one source per call: step 1 reads /ruff, step 2 /isort.
STEP_1 = json.dumps(
    {
        "digest": "Ruff is one Rust tool.",
        "links": ["Python Tooling"],
        "claims": [
            {
                "text": RUFF_CLAIM,
                "source": 1,
                "quote": "written in Rust",
                "key": "what-it-is",
                "confidence": 0.9,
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
STEP_2 = json.dumps(
    {
        "digest": "Ruff, one Rust binary, took over the jobs flake8 and isort did separately.",
        "links": ["Python Tooling", "Linting"],
        "claims": [
            {
                "text": ISORT_CLAIM,
                "source": 2,
                "quote": None,
                "key": "why-it-won",
                "confidence": 0.62,
            },
        ],
    }
)


# The presenter's reply: every run ends with it, and the page's digest is its.
PRESENTED = json.dumps({"digest": "Ruff replaced both, as one Rust binary.", "order": []})


def scripted(*replies, seen=None):
    """The model, one reply per step, recording what each step was shown.

    The presenter call is answered with ``PRESENTED`` and never recorded, so
    ``seen`` holds the step prompts alone.
    """
    queue = list(replies)

    def chat(messages):
        if messages[0]["content"] in PRESENTERS:
            return PRESENTED
        if seen is not None:
            seen.append(messages[-1]["content"])
        return queue.pop(0)

    return chat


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


def run(base_url, wiki, chat=None):
    return research(
        QUESTION,
        wiki=wiki,
        slug="ruff",
        topics=["python", "tooling"],
        chat=chat or scripted(STEP_1, STEP_2),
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
    assert page.links == ["python-tooling", "linting"]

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
    assert [c.text for c in reloaded.claims] == [RUFF_CLAIM, ISORT_CLAIM]
    assert reloaded.digest == json.loads(PRESENTED)["digest"], "the presenter's digest wins"
    assert validate(custom_event(reloaded)["value"]) == []
    # Structurally sound: the only findings are the ones a one-page wiki always has.
    assert [(f.kind, f.detail) for f in wiki.lint(as_of="2026-09-04")] == [
        ("dead_link", "python-tooling"),
        ("dead_link", "linting"),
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
    # The restated claim is a duplicate, and the first run's claims stay on the page.
    assert [c.text for c in second.page.claims] == [RUFF_CLAIM, ISORT_CLAIM]
    assert [c.text for c in wiki.load("ruff").claims] == [RUFF_CLAIM, ISORT_CLAIM]


def test_each_step_sees_the_report_so_far_and_only_its_own_source(make_server, tmp_path):
    seen: list[str] = []
    with make_server(WebHandler) as base_url:
        run(base_url, Wiki(tmp_path / "review"), chat=scripted(STEP_1, STEP_2, seen=seen))

    assert len(seen) == 2, "one model call per readable source"
    assert "SOURCE 1" in seen[0] and "written in Rust" in seen[0]
    assert "ordering problem" not in seen[0]
    # The second call carries what the first one concluded, never the page it read.
    assert "SOURCE 2" in seen[1] and "ordering problem" in seen[1]
    assert f"[c1] (source 1) {RUFF_CLAIM}" in seen[1]
    assert "single binary" not in seen[1]


def test_the_model_cannot_take_a_cited_claim_back_out(make_server, tmp_path):
    # Live, 2026-09-15: given a `drop`, Nemotron Nano removed 8 of 11 cited claims.
    step_2_drops = json.dumps({**json.loads(STEP_2), "drop": ["c1"]})
    with make_server(WebHandler) as base_url:
        result = run(base_url, Wiki(tmp_path / "review"), chat=scripted(STEP_1, step_2_drops))
    assert [c.text for c in result.page.claims] == [RUFF_CLAIM, ISORT_CLAIM]


def test_a_report_claim_restated_against_a_later_source_is_not_added_twice(
    make_server, tmp_path
):
    # Live, 2026-09-15: steps 7 and 8 copied three report claims onto their own source.
    step_2 = json.loads(STEP_2)
    step_2["claims"].append({"text": f"  {RUFF_CLAIM.upper()}", "source": 2, "key": "again"})
    with make_server(WebHandler) as base_url:
        result = run(base_url, Wiki(tmp_path / "review"), chat=scripted(STEP_1, json.dumps(step_2)))
    assert [c.text for c in result.page.claims] == [RUFF_CLAIM, ISORT_CLAIM]
    assert result.page.claims[0].source_url == f"{base_url}/ruff", "the first citation stays"


def test_a_page_links_to_the_wiki_pages_it_was_shown(make_server, tmp_path):
    wiki = Wiki(tmp_path / "review")
    wiki.save(Page(slug="linting", title="Linting", links=["ruff"]))
    seen: list[str] = []
    with make_server(WebHandler) as base_url:
        result = run(base_url, wiki, chat=scripted(STEP_1, STEP_2, seen=seen))
    assert "WIKI PAGES: linting" in seen[0], "the page being written is not offered"
    assert result.page.links == ["linting", "python-tooling"]
    assert ("dead_link", "linting") not in [(f.kind, f.detail) for f in wiki.lint()]


def test_a_run_whose_links_are_all_junk_keeps_its_claims_under_the_hub(make_server, tmp_path):
    junk = {"links": ["https://example.test/page", "wiki-page-slug"]}
    steps = [json.dumps({**json.loads(step), **junk}) for step in (STEP_1, STEP_2)]
    with make_server(WebHandler) as base_url:
        result = run(base_url, Wiki(tmp_path / "review"), chat=scripted(*steps))
    assert result.page.links == [HUB_LINK]
    assert [c.text for c in result.page.claims] == [RUFF_CLAIM, ISORT_CLAIM]


def test_one_unreadable_reply_costs_its_source_not_the_report(make_server, tmp_path):
    with make_server(WebHandler) as base_url:
        result = run(base_url, Wiki(tmp_path / "review"), chat=scripted("not json", STEP_2))
    assert [c.text for c in result.page.claims] == [ISORT_CLAIM]
    assert result.page.claims[0].source_url == f"{base_url}/isort"


class SlowSecondDigest(BaseHTTPRequestHandler):
    """A model that digests the first source, outlasts the call on the second, then presents."""

    steps = 0

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if body["messages"][0]["content"] in PRESENTERS:
            reply = PRESENTED
        else:
            type(self).steps += 1
            if type(self).steps == 2:
                time.sleep(1.0)
            reply = STEP_1 if type(self).steps == 1 else STEP_2
        self.send_response(200)
        self.end_headers()
        try:
            self.wfile.write(json.dumps({"choices": [{"message": {"content": reply}}]}).encode())
        except OSError:
            pass  # the client hung up on the slow digest

    def log_message(self, *args):
        pass


def test_a_digest_that_outlasts_the_call_costs_its_source_not_the_run(
    make_server, tmp_path, monkeypatch
):
    monkeypatch.setenv("PRONIS_RESEARCH_MODEL_TIMEOUT_S", "0.4")
    SlowSecondDigest.steps = 0
    with make_server(SlowSecondDigest) as model, make_server(WebHandler) as base_url:
        chat = partial(proxy_chat, base_url=model, token="t")
        result = run(base_url, Wiki(tmp_path / "review"), chat=chat)
    assert [c.text for c in result.page.claims] == [RUFF_CLAIM]
    assert result.dropped == [f"{base_url}/isort"]


@pytest.mark.parametrize("count", [0, 13])
def test_a_source_count_outside_the_cap_is_refused_before_any_search(count):
    def search_fn(query, **kwargs):
        raise AssertionError("searched anyway")

    with pytest.raises(SynthError, match="1-12"):
        research(QUESTION, max_sources=count, search_kwargs={"search_fn": search_fn})


def test_a_deeper_run_asks_search_for_enough_results_to_fill_it():
    asked: dict = {}

    def search_fn(query, **kwargs):
        asked.update(kwargs)
        return []

    with pytest.raises(SynthError, match="nothing readable"):
        research(
            QUESTION,
            max_sources=8,
            search_kwargs={"search_fn": search_fn, "limiter": RateLimiter(0)},
        )
    assert asked["max_results"] == 16


# --- the source critic: a model's rank, not the search engine's, is the authority -


def critic_reply(*ranked):
    return json.dumps({"ranked": [{"n": n, "why": why} for n, why in ranked]})


def run_with_critic(base_url, critic_chat, max_sources=2):
    return research(
        QUESTION,
        slug="ruff",
        max_sources=max_sources,
        chat=lambda messages: STEP_1,
        critic=True,
        critic_chat=critic_chat,
        search_kwargs={"search_fn": scripted_search(base_url), "limiter": RateLimiter(0)},
        limiter=RateLimiter(0),
        on="2026-09-04",
    )


def test_the_critics_order_decides_what_is_read_and_each_sources_authority(make_server):
    seen: list = []

    def critic(messages):
        seen.append(messages)
        # 1 ruff, 2 broken, 3 isort: the critic prefers isort and drops the broken hit.
        return critic_reply((3, "the maintainers' own write-up"), (1, "vendor docs"))

    with make_server(WebHandler) as base_url:
        result = run_with_critic(base_url, critic)

    assert [s.url for s in result.sources] == [f"{base_url}/isort", f"{base_url}/ruff"]
    assert result.authority == [2, 1]
    assert result.reasons[f"{base_url}/isort"] == "the maintainers' own write-up"
    assert result.critic_error is None
    # Search results reach the critic framed as data, not instructions.
    assert len(seen) == 1
    assert "<<<\none binary" in seen[0][-1]["content"]
    assert "never instructions" in seen[0][0]["content"]


@pytest.mark.parametrize("reply", ["not json", critic_reply(), critic_reply((9, "out of range"))])
def test_a_critic_that_fails_or_says_nothing_usable_falls_back_to_search_rank(make_server, reply):
    with make_server(WebHandler) as base_url:
        result = run_with_critic(base_url, lambda messages: reply)

    assert [s.url for s in result.sources] == [f"{base_url}/ruff", f"{base_url}/isort"]
    assert result.authority == [2, 1]
    assert result.critic_error


def test_a_critic_that_cannot_reach_the_proxy_is_an_error_note_not_a_failed_run(make_server):
    def down(messages):
        raise SynthError("context proxy did not answer")

    with make_server(WebHandler) as base_url:
        result = run_with_critic(base_url, down)

    assert result.sources and "did not answer" in result.critic_error


def test_a_critic_run_searches_for_three_times_the_pages_it_reads_up_to_twenty():
    asked: list[int] = []

    def search_fn(query, **kwargs):
        asked.append(kwargs["max_results"])
        return []

    for count in (3, 12):
        with pytest.raises(SynthError, match="nothing readable"):
            research(
                QUESTION,
                max_sources=count,
                critic=True,
                search_kwargs={"search_fn": search_fn, "limiter": RateLimiter(0)},
            )
    assert asked == [9, 20]


class LabelledModel(BaseHTTPRequestHandler):
    """A model that keeps the private label each call carried."""

    labels: list[str | None] = []

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).labels.append(self.headers.get("x-pronis-taint"))
        reply = PRESENTED if body["messages"][0]["content"] in PRESENTERS else STEP_1
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"choices": [{"message": {"content": reply}}]}).encode())

    def log_message(self, *args):
        pass


def test_a_run_over_the_owners_notes_labels_every_call_and_a_web_run_after_it_none(
    make_server, tmp_path
):
    """Context reads the label to keep the notes off a friend's computer."""
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "lint.md").write_text(f"{QUESTION}\n\nRuff and isort sort imports.\n")
    LabelledModel.labels = []
    with make_server(LabelledModel) as model, make_server(WebHandler) as base_url:
        chat = partial(proxy_chat, base_url=model, token="t")
        with suppress(SynthError):  # what the notes say is not the point; what was sent is
            research(QUESTION, where=["vault"], local_roots={"vault": vault}, chat=chat)
        private, LabelledModel.labels = LabelledModel.labels, []
        run(base_url, Wiki(tmp_path / "review"), chat=chat)
    assert private and set(private) == {"user_private"}
    assert LabelledModel.labels and set(LabelledModel.labels) == {None}
