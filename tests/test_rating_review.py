"""Source rating, round two: contradictions, host edge cases, concurrency, dates, rule errors.

Each test names the review finding it closes. The held-out set at the bottom is the score of
the shipped rules on links labelled by hand before the classifier ever saw them.
"""

from __future__ import annotations

import collections
import json
import threading
from pathlib import Path

import pytest

from research.rating import (
    PRIMARY,
    SECONDARY,
    TERTIARY,
    UNRATED,
    RatingsError,
    RulesError,
    classify,
    domain_of,
    label,
    load,
    load_rules,
    published,
    rate_claims,
    rate_source,
    related_finding,
    same_finding,
    save,
    sync_weak_questions,
    weak_key,
    weak_question,
)
from research.review import ReviewDir
from research.synth import PRESENT_PROMPT, PRESENT_PROMPT_ONE_PLACE
from research.wiki import Wiki

from .test_rating import FACT, QUESTION, SiteHandler, _rated, _step

LIMITED = "Limited support in the sources checked"
FIXTURE = Path(__file__).parent / "fixtures" / "source_labels.json"


@pytest.fixture
def rules():
    return load_rules()


# --- a claim that contradicts another is never its backer ----------------------------


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("API does support streaming responses", "API does NOT support streaming responses"),
        ("Python 3.11 added exception groups", "Python 3.12 added exception groups"),
        ("The service cannot read your files", "The service can read your files"),
        ("L'API ne supporte pas le streaming", "L'API supporte le streaming"),
        ("Ruff has no plugin system for rules", "Ruff has a plugin system for rules"),
    ],
)
def test_a_pair_that_differs_in_a_number_or_a_negation_is_not_one_finding(a, b):
    assert not same_finding(a, b, 0.6)
    assert not same_finding(b, a, 0.6)


def test_a_reworded_claim_is_related_and_only_a_restatement_is_one_finding():
    assert same_finding(FACT, FACT.lower(), 0.6)
    new, then = "Python 3.12 added a new type syntax", "Python 3.12 adds a new type syntax"
    assert not same_finding(new, then, 0.5) and related_finding(new, then, 0.5)


def test_a_contradicting_claim_does_not_corroborate_a_weak_blog_claim(rules):
    blog, docs = "https://medium.com/@a/ruff", "https://docs.astral.sh/ruff/"
    claims = [
        ("a", "The API does support streaming responses.", blog),
        ("b", "The API does not support streaming responses.", docs),
    ]
    out = rate_claims(claims, _rated([blog, docs], rules), rules)
    assert out["a"].corroborators == () and out["a"].weak


# --- the table is read specific first ------------------------------------------------


@pytest.mark.parametrize(
    ("url", "kind"),
    [
        ("https://medium.com/@a/docs/x", TERTIARY),
        ("https://docs.google.com/document/d/1AbC/edit", TERTIARY),
        ("https://github.com/a/b/pull/5", TERTIARY),
        ("https://blog.python.org/2025/01/x.html", TERTIARY),
        ("https://docs.python.org/3/library/json.html", PRIMARY),
        ("https://readthedocs.org/projects/x/", PRIMARY),
        ("https://www.service-public.fr/particuliers/vosdroits/F1", PRIMARY),
        ("https://www.impots.gouv.fr/accueil", PRIMARY),
        ("https://commission.europa.eu/index_en", PRIMARY),
        ("https://www.ucla.edu/about", SECONDARY),
        ("https://example.org/x", UNRATED),
    ],
)
def test_a_specific_host_rule_beats_a_loose_address_rule(rules, url, kind):
    assert classify(url, rules)[0] == kind, url


# --- what counts as one site ----------------------------------------------------------


def test_domain_handles_trailing_dots_ip_hosts_and_shared_hosting():
    assert domain_of("https://docs.python.org./3/") == "python.org"
    assert domain_of("http://127.0.0.1:8000/a") == "127.0.0.1"
    assert domain_of("http://10.0.0.2/a") != domain_of("http://10.0.0.3/a")
    assert domain_of("http://[2001:db8::1]/a") == "2001:db8::1"
    assert domain_of("https://alice.github.io/x") == "alice.github.io"
    assert domain_of("https://alice.github.io/x") != domain_of("https://bob.github.io/x")
    assert domain_of("https://one.blogspot.com/p") == "one.blogspot.com"
    assert domain_of("https://data.gouv.fr/x") == "data.gouv.fr"
    assert domain_of("https://www.ons.gov.uk/x") == "ons.gov.uk"
    assert domain_of("https://bucket.s3.amazonaws.com/k") == "bucket.s3.amazonaws.com"
    assert domain_of("https://news.bbc.co.uk/x") == "bbc.co.uk"
    assert domain_of("https://www.python.org/") == "python.org"


def test_two_personal_sites_on_one_host_corroborate_each_other(rules):
    urls = ["https://alice.github.io/a", "https://bob.github.io/b"]
    out = rate_claims([("a", FACT, urls[0]), ("b", FACT, urls[1])], _rated(urls, rules), rules)
    assert len(out["a"].corroborators) == 1


# --- dates ------------------------------------------------------------------------------


def test_a_year_after_the_run_is_not_a_publication_date():
    assert published("https://example.com/2099/01/x", latest_year=2026) == (None, None)
    future = published("https://example.com/p", "Updated: 2099-01-01", latest_year=2026)
    assert future == (None, None)
    assert published("https://example.com/2026/01/x", latest_year=2026) == ("2026", "url")


@pytest.mark.parametrize(
    ("text", "year"),
    [
        ("Published on March 4, 2023. Body", "2023"),
        ("Last modified: 2024-05-06", "2024"),
        ("Publié le 15 mars 2025 par la rédaction", "2025"),
        ("Mis à jour le 2 janvier 2022", "2022"),
    ],
)
def test_a_text_date_counts_only_beside_a_publication_cue(text, year):
    assert published("https://example.com/p", text) == (year, "text")


def test_a_date_with_no_cue_is_ignored_even_at_the_top():
    body = "Since 1999 the project has shipped; release of March 4, 2023 pending. Body text."
    assert published("https://example.com/p", body) == (None, None)


# --- the label ---------------------------------------------------------------------------


def test_weak_backers_show_apart_from_the_corroboration_count(rules):
    src = rate_source("https://arxiv.org/2025/01/x", "", "2026-12-26", rules)
    assert label(src, 1, 2) == "primary · 2025 · corroborated by 1 (+2 weak)"
    assert label(src, 0, 2) == "primary · 2025 · uncorroborated (+2 weak)"


def test_only_non_weak_backers_count_as_corroboration(rules):
    urls = ["https://arxiv.org/abs/1", "https://medium.com/@a/x", "https://dev.to/b/y"]
    claims = [(f"c{i}", FACT, u) for i, u in enumerate(urls)]
    out = rate_claims(claims, _rated(urls, rules), rules)
    assert out["c0"].label.endswith("uncorroborated (+2 weak)")
    assert out["c1"].label.endswith("corroborated by 1 (+1 weak)")
    assert not out["c0"].weak, "a primary source is not weakened by blogs beside it"


# --- one WEAK question per claim, kept in step with the claim ------------------------------


def test_the_weak_question_is_keyed_on_the_claim_id_and_refreshed_in_place():
    other = "Is it fast?"
    qs = [other, weak_question("aaa", "old text", "tertiary"), "WEAK[bbb]: kept"]
    out = sync_weak_questions(qs, [("aaa", "new text")], {"aaa"}, {"aaa"}, "tertiary")
    assert out[0] == other and out[2] == "WEAK[bbb]: kept"
    assert out[1] == weak_question("aaa", "new text", "tertiary") and len(out) == 3
    again = sync_weak_questions(out, [("aaa", "new text")], {"aaa"}, {"aaa"}, "tertiary")
    assert again == out, "idempotent"


def test_a_claim_no_longer_weak_loses_its_line_and_a_claim_not_on_the_page_gets_none():
    qs = [weak_question("aaa", "t", "tertiary")]
    assert sync_weak_questions(qs, [("aaa", "t")], set(), {"aaa"}, "tertiary") == []
    assert sync_weak_questions([], [("aaa", "t")], {"aaa"}, set(), "tertiary") == [], "not held"
    assert sync_weak_questions(qs, [("aaa", "t2")], {"aaa"}, set(), "tertiary") == qs
    held = sync_weak_questions([], [("aaa", "t")], {"aaa"}, {"aaa"}, "tertiary")
    assert held == qs, "a weak claim the page carries (a duplicate too) has its line"
    assert weak_key("aaa") in qs[0]


def test_two_runs_of_one_question_leave_one_weak_line(make_server, tmp_path):
    from research.polite import RateLimiter
    from research.synth import research

    from .test_rating import BLOG_TEXT, DOCS_TEXT, QUESTION, SITE, SiteHandler, _step

    assert BLOG_TEXT in SITE.values() and DOCS_TEXT in SITE.values()
    blog_claim = "Ruff is the fastest Python linter ever written."
    wiki = Wiki(tmp_path / "review")
    with make_server(SiteHandler) as base:

        def run():
            def chat(messages):
                if "Limited" in messages[0]["content"] or "digest" in messages[0]["content"][:200]:
                    return json.dumps({"digest": "d", "order": ["c1"]})
                return _step(blog_claim, "fastest Python linter", "speed")

            def search_fn(query, **kwargs):
                return [{"title": "b", "href": f"{base}/blog/ruff", "body": "x"}]

            return research(
                QUESTION, wiki=wiki, slug="ruff", topics=["python"], chat=chat,
                search_kwargs={"search_fn": search_fn, "limiter": RateLimiter(0)},
                limiter=RateLimiter(0), on="2026-12-26",
            )

        run()
        run()
    page = wiki.load("ruff")
    lines = [q for q in page.questions if q.startswith("WEAK[")]
    assert len(lines) == 1, page.questions


# --- the stored file: concurrent saves, a bad file, one commit -----------------------------


def test_sixteen_concurrent_saves_lose_nothing(tmp_path, rules):
    urls = [f"https://site{i}.example/p" for i in range(16)]
    sources = [rate_source(u, "", "2026-12-26", rules) for u in urls]
    errors: list[BaseException] = []

    def worker(src):
        try:
            save(tmp_path, "page", [src], [])
        except BaseException as exc:  # noqa: BLE001 - the test reports whatever a thread hit
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(s,)) for s in sources]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    assert set(load(tmp_path, "page")["sources"]) == {s.url for s in sources}
    assert not list((tmp_path / ".ratings").glob("*.tmp")), "no temp file is left behind"


@pytest.mark.parametrize("body", ["{not json", "[]", '{"sources": 1, "claims": {}}', ""])
def test_a_damaged_rating_file_raises_a_named_error(tmp_path, body):
    path = tmp_path / ".ratings" / "p.json"
    path.parent.mkdir()
    path.write_text(body)
    with pytest.raises(RatingsError, match="p.json"):
        load(tmp_path, "p")
    with pytest.raises(RatingsError):
        save(tmp_path, "p", [], [])
    assert path.read_text() == body, "a damaged file is never overwritten silently"


def test_the_page_and_its_ratings_are_one_commit(tmp_path):
    root = ReviewDir(tmp_path)
    (tmp_path / "wiki" / ".ratings").mkdir(parents=True)
    (tmp_path / "wiki" / ".ratings" / "a.json").write_text("{}")
    root.write("wiki", "a.md", "# a\n", also=(".ratings/a.json", ".ratings/missing.json"))
    (change,) = root.since("1970-01-01")["wiki"]
    assert set(change.paths) == {"wiki/a.md", "wiki/.ratings/a.json"}


# --- a bad rule names its file and key -------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "needle"),
    [
        ('[[rule]]\nkind = "gold"\nhost = "a.com"\n', "kind"),
        ('[[rule]]\nkind = "primary"\nhost = 3\n', "host"),
        ('[[rule]]\nkind = "primary"\nhost = "a.com"\nhots = "x"\n', "hots"),
        ("[settings]\nold_years = \"ten\"\n", "old_years"),
        ("[settings]\nsimilar = 7\n", "similar"),
        ("[settings]\nweak_kinds = \"tertiary\"\n", "weak_kinds"),
        ("[settings]\nbogus = 1\n", "bogus"),
    ],
)
def test_a_bad_user_rule_raises_naming_the_file_and_the_key(tmp_path, body, needle):
    own = tmp_path / "mine.toml"
    own.write_text(body)
    with pytest.raises(RulesError) as err:
        load_rules(own)
    assert "mine.toml" in str(err.value) and needle in str(err.value)


# --- the held-out set ------------------------------------------------------------------------


def _score(rows, rules):
    confusion = collections.Counter()
    for row in rows:
        confusion[(row["label"], classify(row["url"], rules)[0])] += 1
    right = sum(n for (want, got), n in confusion.items() if want == got)
    return right / len(rows), confusion


def test_held_out_links_labelled_by_hand_before_the_classifier_ran(rules):
    """Floors sit one link below what the shipped rules score on 2026-12-26.

    The score is 40%, 46% on the unseen runs, and 12 rated of which 10 are right (83%, the
    floor is 9 of 12, 75%).

    The margin is one link's worth, so a single relabel does not trip them; a rule change must
    not lower the score further.

    The set is every source link a stored run held (var/review/wiki, read-only) outside the run
    the rules were written from. Most hosts there are unknown to a small table, so they come out
    ``unrated``: that is the table's honest answer and the largest confusion, not a bug. What
    the table does rate must be right far more often than not.
    """
    data = json.loads(FIXTURE.read_text())
    rows = data["rows"]
    assert len(rows) >= 25, "the set is real-sized, not a stub"
    assert len({r["run"] for r in rows}) >= 3
    assert {r["label"] for r in rows} == {PRIMARY, SECONDARY, TERTIARY}
    unseen = [r for r in rows if r["set"] == "unseen run"]
    assert len(unseen) >= 10 and len({r["run"] for r in unseen}) >= 3

    accuracy, confusion = _score(rows, rules)
    held_out, _ = _score(unseen, rules)
    rated = [r for r in rows if classify(r["url"], rules)[0] != UNRATED]
    precision = sum(classify(r["url"], rules)[0] == r["label"] for r in rated) / len(rated)

    assert accuracy >= 0.36, confusion
    assert held_out >= 0.38
    assert len(rated) >= 11 and precision >= 0.75, "when it commits to a kind it is mostly right"


# --- second review: units, order, case, legacy lines, re-asks, lent answers -----------------


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("The upload limit is 10 MB per file", "The upload limit is 10 GB per file"),
        ("Support lasts 5 years after release", "Support lasts 5 months after release"),
        ("Latency drops by 40% with the cache", "Latency drops by 40 ms with the cache"),
    ],
)
def test_the_same_number_with_another_unit_is_not_one_finding(a, b):
    assert not same_finding(a, b, 0.5)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("The upload limit is 1,000 MB per file", "The upload limit is 1000 MB per file"),
        ("The upload limit is 10 MB per file", "The upload limit is 10.0 MB per file"),
        ("Support lasts 5 years after release", "Support lasts 5 year after release"),
        ("Support lasts 5 years after release", "Support lasts 5 yrs after release"),
    ],
)
def test_one_number_written_two_ways_is_one_finding(a, b):
    assert same_finding(a, b, 0.5)


@pytest.mark.parametrize(
    ("url", "kind"),
    [
        ("https://www.nasa.gov/blog/artemis-update/", PRIMARY),
        ("https://en.wikipedia.org/wiki/Blog/history", SECONDARY),
        ("https://example.org/blog/post", TERTIARY),
    ],
)
def test_a_blog_path_does_not_beat_a_primary_or_secondary_host(rules, url, kind):
    assert classify(url, rules)[0] == kind, url


def test_rules_match_without_regard_to_case(tmp_path, monkeypatch):
    own = tmp_path / "mine.toml"
    own.write_text('[[rule]]\nkind = "primary"\nhost = "PentestKing.COM"\npath = "/Blog/"\n')
    mine = load_rules(own)
    assert classify("https://pentestking.com/blog/x", mine)[0] == PRIMARY
    assert classify("https://PENTESTKING.com/BLOG/x", mine)[0] == PRIMARY


def test_a_first_commit_weak_line_is_replaced_never_left_beside_the_new_one():
    legacy = "WEAK: Blog says X. — only blogs back this (tertiary · undated); treat it."
    qs = ["Other?", legacy]
    out = sync_weak_questions(qs, [("aaa", "Blog says X.")], {"aaa"}, {"aaa"}, "tertiary")
    assert out == ["Other?", weak_question("aaa", "Blog says X.", "tertiary")]
    dup = sync_weak_questions(qs, [("aaa", "Blog says X.")], {"aaa"}, set(), "tertiary")
    migrated = ["Other?", weak_question("aaa", "Blog says X.", "tertiary")]
    assert dup == migrated, "a duplicate is migrated too"
    strong = sync_weak_questions(qs, [("aaa", "Blog says X.")], set(), {"aaa"}, "tertiary")
    assert strong == ["Other?"], "a claim no longer weak loses the old line as well"


def test_a_validated_also_path_stays_inside_the_review_dir(tmp_path):
    root = ReviewDir(tmp_path / "r")
    for bad in ("/etc/passwd", "../x.json", ".ratings/../../x", ""):
        with pytest.raises(ValueError, match="also"):
            root.write("wiki", "a.md", "# a\n", also=(bad,))


def test_the_lent_answer_marks_a_weak_finding(rules):
    from research.plugin import lent_answer

    text = lent_answer(
        {
            "digest": "D.",
            "claims": [
                {"text": "A.", "url": "https://a.example", "weak": True},
                {"text": "B.", "url": "https://b.example", "weak": False},
                {"text": "C.", "url": "https://b.example"},
            ],
        }
    )
    lines = text.splitlines()
    assert "1. A. [1] (Limited support in the sources checked: an opinion)" in lines
    assert "2. B. [2]" in lines and "3. C. [2]" in lines


# --- a re-ask never lets a duplicate weaken or flag what the page already holds -------------

SHARED = "Ruff is a Python linter and formatter written in Rust."


def _two_site_run(base, wiki, pages):
    """One run over ``pages`` (paths on the fake site); each page states ``SHARED``."""
    from research.polite import RateLimiter
    from research.synth import research

    replies = {
        "side projects": _step(SHARED, "fastest Python linter", "what"),
        "flake8 plugin": _step(SHARED, "written in Rust", "what", source=2),
    }

    def chat(messages):
        if messages[0]["content"].startswith((PRESENT_PROMPT[:40], PRESENT_PROMPT_ONE_PLACE[:40])):
            return json.dumps({"digest": "Ruff is a Rust linter.", "order": []})
        return next(reply for word, reply in replies.items() if word in messages[-1]["content"])

    def search_fn(query, **kwargs):
        # Two hosts for one server: corroboration counts distinct sites.
        other = base.replace("127.0.0.1", "localhost")
        return [
            {"title": p, "href": f"{other if p.startswith('/docs') else base}{p}", "body": "x"}
            for p in pages
        ]

    return research(
        QUESTION,
        wiki=wiki,
        slug="ruff",
        topics=["python"],
        chat=chat,
        search_kwargs={"search_fn": search_fn, "limiter": RateLimiter(0)},
        limiter=RateLimiter(0),
        on="2026-12-26",
    )


def _save_run(wiki, result):
    save(wiki.root, "ruff", result.source_ratings, result.claim_ratings.values())
    return load(wiki.root, "ruff")["claims"]


def test_a_re_ask_with_only_the_blog_keeps_the_stored_label_and_lists_nothing_weak(
    make_server, tmp_path
):
    wiki = Wiki(tmp_path / "review" / "wiki")
    with make_server(SiteHandler) as base:
        first = _two_site_run(base, wiki, ["/blog/ruff", "/docs/ruff"])
        before = _save_run(wiki, first)
        assert before and not any(c["weak"] for c in before.values()), "the docs page backs it"
        second = _two_site_run(base, wiki, ["/blog/ruff"])
    assert all(c.weak for c in second.claim_ratings.values()), "alone, the blog claim is weak"
    assert LIMITED not in second.page.digest, "a duplicate is not a new opinion"
    assert not [q for q in second.page.questions if q.startswith("WEAK")]
    after = _save_run(wiki, second)
    assert after == before, "a duplicate never overwrites a label the page already carries"


def test_a_new_claim_in_a_re_ask_is_rated_and_listed_when_weak(make_server, tmp_path):
    wiki = Wiki(tmp_path / "review" / "wiki")
    with make_server(SiteHandler) as base:
        result = _two_site_run(base, wiki, ["/blog/ruff"])
    assert result.claim_ratings and all(c.weak for c in result.claim_ratings.values())
    assert LIMITED in result.page.digest and SHARED in result.page.digest
    stored = _save_run(wiki, result)
    assert stored and all(c["weak"] for c in stored.values()), "a first sighting is stored as is"


def test_a_failed_ratings_write_after_the_page_warns_and_never_crashes(
    make_server, tmp_path, monkeypatch, capsys
):
    from research import cli

    from .test_cli import WebHandler, _ask

    def broken(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(cli.rating, "save", broken)
    wiki = Wiki(tmp_path / "review" / "wiki")
    with make_server(WebHandler) as base:
        result = _ask(wiki, base)
    assert result["warning"].startswith("ratings not saved") and "No space" in result["warning"]
    assert wiki.path(result["slug"]).exists() and result["markdown"]
    assert "ratings not saved" in capsys.readouterr().err
