"""Source rating: the rubric on real-shaped links, corroboration, dates, output, weak claims.

The URLs in ``REAL_URLS`` are copied from pages a real run stored (``var/review/wiki``), so the
rubric is tried on the links research actually meets, not on ones written to pass.
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler

import pytest

from research.panel import panel, validate
from research.polite import RateLimiter
from research.rating import (
    LOCAL,
    PRIMARY,
    SECONDARY,
    TERTIARY,
    UNRATED,
    RatingsError,
    RulesError,
    annotate_markdown,
    classify,
    domain_of,
    label,
    load,
    load_rules,
    published,
    rate_claims,
    rate_source,
    ratings_path,
    same_finding,
    save,
    weak_key,
    weak_question,
)
from research.synth import PRESENT_PROMPT, PRESENT_PROMPT_ONE_PLACE, research, weak_mark
from research.wiki import Claim, Page, Wiki

from .conftest import strip_ratings

REAL_URLS = {
    "https://arxiv.org/abs/2507.21504": PRIMARY,
    "https://pentest-standard.readthedocs.io/en/latest/intelligence_gathering.html": PRIMARY,
    "https://pypi.org/project/OpenJarvis/": PRIMARY,
    "https://github.com/open-jarvis/OpenJarvis": PRIMARY,
    "https://www.home-assistant.io/integrations/wyoming/": UNRATED,
    "https://openai.com/index/browsecomp/": UNRATED,
    "https://dataconomy.com/2026/03/16/openjarvis-local-first-ai-agents/": UNRATED,
    "https://joecarlsmith.com/2025/02/13/how-do-we-solve-the-alignment-problem/": UNRATED,
    "https://en.wikipedia.org/wiki/What_is_the_meaning_of_life?": SECONDARY,
    "https://themenonlab.blog/blog/openjarvis-stanford-local-first-personal-ai-agents/": TERTIARY,
    "https://pentestking.com/blog/reconnaissance-penetration-testing-gather-intelligence": TERTIARY,
    "https://www.espectrosint.com/blog/osint-recon-guide": TERTIARY,
    "https://gist.github.com/dexhorthy/abc123": TERTIARY,
    "https://www.linkedin.com/posts/someone_openjarvis-activity-123": TERTIARY,
    "https://grokipedia.com/page/ddgs_Python_library": TERTIARY,
    "https://deepwiki.com/open-jarvis/OpenJarvis": TERTIARY,
    "https://github.com/open-jarvis/OpenJarvis/issues/12": TERTIARY,
    "/home/someone/notes/plan.md": LOCAL,
}


@pytest.fixture
def rules():
    return load_rules()


def test_the_rubric_on_links_a_real_run_stored(rules):
    assert len(REAL_URLS) > 10
    assert {PRIMARY, SECONDARY, TERTIARY, UNRATED, LOCAL} <= set(REAL_URLS.values())
    for url, kind in REAL_URLS.items():
        assert classify(url, rules)[0] == kind, url


def test_the_rule_that_decided_is_named_so_a_reader_can_disagree(rules):
    assert classify("https://arxiv.org/abs/2507.21504", rules) == (PRIMARY, "host=arxiv.org")
    assert classify("https://example.com/x", rules) == (UNRATED, "no rule matches")


def test_the_shipped_table_is_data_with_every_kind_in_it(rules):
    assert len(rules.rules) > 20
    assert {r["kind"] for r in rules.rules} == {PRIMARY, SECONDARY, TERTIARY}


def test_your_own_rules_win_and_settings_merge(tmp_path, monkeypatch):
    own = tmp_path / "mine.toml"
    own.write_text(
        '[settings]\nold_years = 2\n[[rule]]\nkind = "primary"\nhost = "pentestking.com"\n'
    )
    monkeypatch.setenv("PRONIS_RESEARCH_SOURCE_RULES", str(own))
    mine = load_rules()
    url = "https://pentestking.com/blog/reconnaissance"
    assert classify(url, mine)[0] == PRIMARY, "the owner's host rule beats the shipped /blog/ rule"
    assert mine.old_years == 2 and mine.similar == 0.6
    monkeypatch.delenv("PRONIS_RESEARCH_SOURCE_RULES")
    assert classify(url, load_rules())[0] == TERTIARY, "read on every call, not at import"


@pytest.mark.parametrize(
    "body",
    [
        '[[rule]]\nkind = "gold"\nhost = "a.com"\n',
        "not toml [",
        '[[rule]]\nkind = "primary"\n',
        '[settings]\nweak_kinds = ["gold"]\n',
    ],
)
def test_an_unusable_rules_file_stops_the_run_naming_the_file(tmp_path, body):
    own = tmp_path / "bad.toml"
    own.write_text(body)
    with pytest.raises(RulesError, match="bad.toml|weak_kinds"):
        load_rules(own)


def test_domain_collapses_subdomains_and_short_second_levels():
    assert domain_of("https://docs.python.org/3/") == "python.org"
    assert domain_of("https://www.python.org/") == "python.org"
    assert domain_of("https://news.bbc.co.uk/x") == "bbc.co.uk"


# --- dates ------------------------------------------------------------------------


def test_a_year_in_the_link_wins_and_a_page_with_none_is_undated():
    assert published("https://dataconomy.com/2026/03/16/openjarvis/") == ("2026", "url")
    assert published("https://blog.example.com/posts/hello-2024-11-02") == ("2024", "url")
    assert published("https://arxiv.org/abs/2507.21504") == (None, None), "an id is not a date"
    assert published("https://example.com/post", "no date in here") == (None, None)


def test_a_date_in_the_top_of_the_text_counts_and_one_deep_in_it_does_not():
    assert published("https://example.com/p", "Published 2025-02-13\nBody") == ("2025", "text")
    assert published("https://example.com/p", "Posted March 4, 2023. Body") == ("2023", "text")
    assert published("https://example.com/p", "x" * 900 + " 2025-02-13") == (None, None)


def test_old_is_set_from_the_run_date_and_missing_date_is_never_old(rules):
    old = rate_source("https://a.com/2015/01/x", "", "2026-12-26", rules)
    new = rate_source("https://a.com/2025/01/x", "", "2026-12-26", rules)
    none = rate_source("https://a.com/x", "", "2026-12-26", rules)
    assert (old.old, new.old, none.old) == (True, False, False)
    assert none.published is None and none.retrieved == "2026-12-26"
    assert old.to_json()["published_from"] == "url", "the raw inputs are kept"


# --- corroboration ----------------------------------------------------------------

FACT = "Ruff is a Python linter written in Rust and replaces flake8."


def _rated(urls, rules):
    return {u: rate_source(u, "", "2026-12-26", rules) for u in urls}


def test_corroboration_counts_distinct_other_domains(rules):
    urls = [
        "https://docs.astral.sh/ruff/",
        "https://arxiv.org/abs/2507.21504",
        "https://www.arxiv.org/pdf/2507.21504",  # same site as the one above
        "https://en.wikipedia.org/wiki/Ruff",
    ]
    claims = [(f"c{i}", FACT, u) for i, u in enumerate(urls)]
    out = rate_claims(claims, _rated(urls, rules), rules)
    assert len(out) == 4
    assert len(out["c0"].corroborators) == 2, "arxiv counts once, wikipedia once"
    assert len(out["c1"].corroborators) == 2, "arxiv is not its own corroborator"
    assert out["c0"].label.endswith("corroborated by 2")


def test_a_run_dropped_restatement_still_counts_and_an_unrelated_claim_does_not(rules):
    urls = ["https://a.example/x", "https://b.example/y", "https://c.example/z"]
    claims = [("k1", FACT, urls[0]), ("k2", "The moon is made of rock and dust.", urls[1])]
    out = rate_claims(claims, _rated(urls, rules), rules, {"k1": [urls[2], urls[0]]})
    assert out["k1"].corroborators == (urls[2],)
    assert out["k2"].corroborators == ()
    assert same_finding(FACT, FACT.upper(), 0.6) and not same_finding(FACT, claims[1][1], 0.6)


# --- the reader's line ------------------------------------------------------------


def test_the_label_reads_kind_year_and_backing(rules):
    src = rate_source("https://arxiv.org/2025/01/x", "", "2026-12-26", rules)
    assert label(src, 3) == "primary · 2025 · corroborated by 3"
    assert label(src, 0) == "primary · 2025 · uncorroborated"
    undated = rate_source("https://pypi.org/project/x/", "", "2026-12-26", rules)
    assert label(undated, 0) == "primary · undated · uncorroborated"
    old = rate_source("https://pypi.org/2010/01/x", "", "2026-12-26", rules)
    assert label(old, 1) == "primary · 2010 (old) · corroborated by 1"
    assert label(None, 0) == "unrated"


# --- weak claims ------------------------------------------------------------------


def test_a_claim_only_a_blog_backs_is_weak_and_a_primary_backer_clears_it(rules):
    blog, docs, news = (
        "https://themenonlab.blog/blog/ruff/",
        "https://docs.astral.sh/ruff/",
        "https://en.wikipedia.org/wiki/Ruff",
    )
    lone = rate_claims([("a", FACT, blog)], _rated([blog], rules), rules)
    assert lone["a"].weak
    backed = rate_claims([("a", FACT, blog), ("b", FACT, docs)], _rated([blog, docs], rules), rules)
    assert not backed["a"].weak and not backed["b"].weak
    two_blogs = [blog, "https://medium.com/@x/ruff"]
    both = rate_claims(
        [("a", FACT, two_blogs[0]), ("b", FACT, two_blogs[1])], _rated(two_blogs, rules), rules
    )
    assert both["a"].weak and both["b"].weak, "two weak sites are still weak"
    unknown = rate_claims(
        [("a", FACT, "https://example.com/x")], _rated(["https://example.com/x"], rules), rules
    )
    assert not unknown["a"].weak, "an unrated host is not judged weak"
    assert not rate_claims([("a", FACT, news)], _rated([news], rules), rules)["a"].weak


def test_weak_kinds_is_a_setting(tmp_path):
    own = tmp_path / "s.toml"
    own.write_text('[settings]\nweak_kinds = ["tertiary", "secondary"]\n')
    strict = load_rules(own)
    wiki = "https://en.wikipedia.org/wiki/Ruff"
    out = rate_claims([("a", FACT, wiki)], _rated([wiki], strict), strict)
    assert out["a"].weak


# --- stored beside the page, shown next to the claim -------------------------------


def _page_with():
    claim = Claim(
        text=FACT,
        source_url="https://themenonlab.blog/blog/ruff/",
        retrieved_at="2026-12-26",
        grade="quoted",
        quote="Rust",
    )
    return Page(
        slug="ruff", title="Ruff", topics=["python"], claims=[claim], digest="d", links=["linting"]
    ), claim


def test_ratings_are_saved_merged_and_laid_over_the_markdown(tmp_path, rules):
    page, claim = _page_with()
    wiki = Wiki(tmp_path / "wiki")
    wiki.ingest(page, [claim], on="2026-12-26")
    url = claim.source_url
    src = rate_source(url, "", "2026-12-26", rules)
    rating = rate_claims([(claim.id, claim.text, url)], {url: src}, rules)[claim.id]
    assert ratings_path(wiki.root, "ruff").parent.name == ".ratings"
    save(wiki.root, "ruff", [src], [rating])
    other = rate_source("https://arxiv.org/abs/1", "", "2026-12-26", rules)
    save(wiki.root, "ruff", [other], [])
    stored = load(wiki.root, "ruff")
    assert set(stored["sources"]) == {url, other.url}, "a second run keeps the first's sources"
    assert stored["sources"][url]["rule"], "the raw inputs are stored"
    shown = annotate_markdown(wiki.path("ruff").read_text(), stored)
    line = next(ln for ln in shown.splitlines() if claim.text in ln)
    assert f" · {rating.label} · ^c-{claim.id}" in line
    assert strip_ratings(shown) == wiki.path("ruff").read_text()


def test_a_history_line_is_never_decorated():
    stored = {"claims": {"abcdef0123": {"label": "primary · 2025 · uncorroborated"}}, "sources": {}}
    text = "- 2026-12-26: replaced a claim · ^c-abcdef0123\n"
    assert annotate_markdown(text, stored) == text


def test_a_corrupt_rating_file_fails_loudly_not_as_unrated(tmp_path):
    path = ratings_path(tmp_path, "p")
    path.parent.mkdir(parents=True)
    path.write_text("{not json")
    with pytest.raises(RatingsError, match="p.json"):
        load(tmp_path, "p")


def test_the_panel_shows_the_label_and_the_weak_question(rules):
    page, claim = _page_with()
    page.questions = [weak_question(claim.id, claim.text, 'tertiary')]
    value = panel(page, ratings={claim.id: "tertiary · undated · uncorroborated"})
    assert validate(value) == []
    shown = json.dumps(value, ensure_ascii=False)
    assert "tertiary · undated · uncorroborated" in shown and "weak source" in shown


# --- the whole run: a lone blog claim is flagged -----------------------------------

BLOG_TEXT = (
    "Ruff is the fastest Python linter ever written and nothing else will matter in two years, "
    "says this author, who has used it for a week on side projects and found it wonderful."
)
DOCS_TEXT = (
    "Ruff is a Python linter and formatter written in Rust, documented here in full with every "
    "rule it ships and how each rule maps to the flake8 plugin it replaces."
)
SITE = {"/blog/ruff": BLOG_TEXT, "/docs/ruff": DOCS_TEXT}
QUESTION = "is ruff the best python linter"


class SiteHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = SITE.get(self.path)
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(f"<html><body><article><p>{body}</p></article></body></html>".encode())

    def log_message(self, *args):
        pass


def _step(text, quote, key, source=1):
    return json.dumps(
        {
            "digest": "d",
            "links": ["Linting"],
            "claims": [
                {"text": text, "source": source, "quote": quote, "key": key, "confidence": 0.8}
            ],
        }
    )


def test_a_lone_blog_claim_is_flagged_sorted_last_and_not_stated_as_fact(make_server, tmp_path):
    blog_claim = "Ruff is the fastest Python linter ever written."
    docs_claim = "Ruff is a Python linter and formatter written in Rust."
    steps = {
        "side projects": _step(blog_claim, "fastest Python linter", "speed"),
        "flake8 plugin": _step(docs_claim, "written in Rust", "what", source=2),
    }
    presenter_saw = []

    def chat(messages):
        if messages[0]["content"].startswith((PRESENT_PROMPT[:40], PRESENT_PROMPT_ONE_PLACE[:40])):
            presenter_saw.append(messages)
            # The model orders the blog claim first; code must still put it last.
            return json.dumps({"digest": "Ruff is a Rust linter.", "order": ["c1", "c2"]})
        # Which page a step reads depends on the run's order: answer by what it was shown.
        return next(reply for word, reply in steps.items() if word in messages[-1]["content"])

    wiki = Wiki(tmp_path / "review")
    with make_server(SiteHandler) as base:

        def search_fn(query, **kwargs):
            return [
                {"title": "b", "href": f"{base}/blog/ruff", "body": "x"},
                {"title": "d", "href": f"{base}/docs/ruff", "body": "y"},
            ]

        result = research(
            QUESTION,
            wiki=wiki,
            slug="ruff",
            topics=["python"],
            chat=chat,
            search_kwargs={"search_fn": search_fn, "limiter": RateLimiter(0)},
            limiter=RateLimiter(0),
            on="2026-12-26",
        )

    kinds = {r.url.rsplit("/", 2)[1]: r.kind for r in result.source_ratings}
    assert kinds == {"blog": TERTIARY, "docs": PRIMARY}, "both sources rated"
    assert len(result.claim_ratings) == 2
    weak = [c for c in result.page.claims if result.claim_ratings[c.id].weak]
    assert [c.text for c in weak] == [blog_claim]
    assert result.page.claims[-1].text == blog_claim, "weak claims sort after the rest"
    (messages,) = presenter_saw
    marked = [ln for ln in messages[-1]["content"].splitlines() if weak_mark('tertiary') in ln]
    assert len(marked) == 1 and blog_claim in marked[0]
    assert "never state it as fact" in messages[0]["content"]
    weak_id = weak[0].id
    assert [q for q in result.page.questions if q.startswith(weak_key(weak_id))]
    assert "Limited support in the sources checked" in result.page.digest
    assert blog_claim in result.page.digest
    assert result.page.digest.startswith("Ruff is a Rust linter.")
    assert not any(docs_claim in q for q in result.page.questions)
    assert "WEAK" not in wiki.path("ruff").read_text().split("## Claims")[0]
