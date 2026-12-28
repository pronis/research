"""Source rating, review follow-up: contradictions, order, the presenter, rule changes, wording.

Each test names the finding of the review of pull request 17 it closes.
"""

from __future__ import annotations

import itertools
from pathlib import Path

import pytest

from research import rating
from research.rating import (
    TERTIARY,
    label,
    load,
    load_rules,
    page_weak,
    rate_claims,
    rate_source,
    related_finding,
    same_finding,
    save,
    weak_question,
    weak_rule,
)
from research.synth import Claim, present_prompt, weak_heading, weak_list, weak_mark
from research.wiki import Wiki

from .test_rating import FACT, SiteHandler
from .test_rating_review import SHARED, _two_site_run

ROOT = Path(__file__).parent.parent
T = 0.6


@pytest.fixture
def rules():
    return load_rules()


def _rated(urls, rules):
    return {u: rate_source(u, "", "2026-12-28", rules) for u in urls}


# --- 1. a contradiction never clears the warning --------------------------------------

FLIPS = [
    (
        "The council approved the new transport plan for Brussels on Tuesday",
        "The council rejected the new transport plan for Brussels on Tuesday",
    ),
    (
        "Le conseil a approuvé le nouveau plan de transport pour Bruxelles mardi",
        "Le conseil a rejeté le nouveau plan de transport pour Bruxelles mardi",
    ),
    (
        "France exports electric vehicles to Germany",
        "Germany exports electric vehicles to France",
    ),
]


@pytest.mark.parametrize(("a", "b"), FLIPS)
def test_a_flip_is_related_never_the_same_finding(a, b):
    assert related_finding(a, b, 0.5) and related_finding(b, a, 0.5)
    assert not same_finding(a, b, 0.5) and not same_finding(b, a, 0.5)


@pytest.mark.parametrize(("a", "b"), FLIPS)
def test_a_contradicting_report_is_shown_as_related_and_the_blog_claim_stays_weak(a, b, rules):
    blog, news = "https://medium.com/@x/post", "https://www.reuters.com/world/story"
    for first, second in ((a, b), (b, a)):
        out = rate_claims(
            [("blog", first, blog), ("news", second, news)], _rated([blog, news], rules), rules
        )
        claim = out["blog"]
        assert claim.weak, "a contradicting secondary report must not clear the warning"
        assert claim.corroborators == () and claim.related == (news,)
        assert claim.label.endswith("uncorroborated (1 related report, not counted)")


def test_the_same_claim_reworded_in_the_same_order_still_backs(rules):
    blog, news = "https://medium.com/@x/post", "https://www.reuters.com/world/story"
    out = rate_claims(
        [("blog", FACT, blog), ("news", FACT.replace("replaces", "supersedes"), news)],
        _rated([blog, news], rules),
        rules,
    )
    assert out["blog"].corroborators == (news,) and not out["blog"].weak


# --- 2. the order evidence arrives in changes nothing ----------------------------------


def test_two_restatements_from_one_site_give_one_answer_in_either_order(rules):
    blog = "https://medium.com/@x/post"
    blog_host, news = "https://blog.reuters.com/a", "https://www.reuters.com/a"
    assert rate_source(blog_host, "", "2026-12-28", rules).kind == TERTIARY
    seen = set()
    for order in itertools.permutations([blog_host, news]):
        out = rate_claims(
            [("k", FACT, blog)], _rated([blog, blog_host, news], rules), rules, {"k": list(order)}
        )["k"]
        seen.add((out.corroborators, out.label, out.weak, out.weak_backers))
    assert len(seen) == 1, seen
    (corroborators, text, weak, _), = seen
    assert corroborators == (news,) and text.endswith("corroborated by 1") and not weak


def test_a_confident_report_beats_a_related_one_from_the_same_site(rules):
    blog = "https://medium.com/@x/post"
    one, two = "https://www.reuters.com/a", "https://www.reuters.com/b"
    for claims in itertools.permutations(
        [("n1", FACT, one), ("n2", "Ruff replaces flake8 and Rust is a linter Python", two)]
    ):
        out = rate_claims([("b", FACT, blog), *claims], _rated([blog, one, two], rules), rules)
        assert len(out["b"].corroborators) + len(out["b"].related) == 1


# --- 3. the presenter cannot leave a bare assertion over weak evidence ------------------


def test_a_presenter_that_ignores_the_warning_still_leads_with_it(make_server, tmp_path):
    wiki = Wiki(tmp_path / "review" / "wiki")
    with make_server(SiteHandler) as base:
        result = _two_site_run(base, wiki, ["/blog/ruff"])  # its fake presenter asserts a fact
    digest = result.page.digest
    assert digest.startswith("Limited support in the sources checked"), digest
    assert f"127.0.0.1 reports that {SHARED}" in digest
    assert "Ruff is a Rust linter." not in digest, "the unchecked summary is replaced"
    assert "tertiary" in digest.splitlines()[0], "the lead names the configured rule"


def test_with_some_strong_evidence_the_summary_stays():
    claims = [Claim("A.", "https://a.example", "2026-12-28", "paraphrased")]
    digest = weak_list("Summary.", claims, set(), {claims[0].id}, "tertiary")
    assert digest == "Summary."


# --- 4. a rule change reaches the saved rating, the page and the cockpit alike ----------


def _rules_file(tmp_path, monkeypatch, kind):
    own = tmp_path / "rules.toml"
    own.write_text(f'[[rule]]\nhost = "127.0.0.1"\nkind = "{kind}"\n')
    monkeypatch.setenv(rating.RULES_ENV, str(own))


def _asked(wiki, base):
    result = _two_site_run(base, wiki, ["/blog/ruff"])
    claims = result.claim_ratings.values()  # what `cmd_ask` stores after the run
    save(wiki.root, "ruff", result.source_ratings, claims, result.settled)
    return result


def _weak_lines(wiki):
    return [q for q in wiki.load("ruff").questions if q.startswith("WEAK[")]


def test_a_rule_change_secondary_to_tertiary_adds_the_weak_line_for_the_same_claim(
    make_server, tmp_path, monkeypatch
):
    wiki = Wiki(tmp_path / "review" / "wiki")
    with make_server(SiteHandler) as base:
        _rules_file(tmp_path, monkeypatch, "secondary")
        _asked(wiki, base)
        assert not _weak_lines(wiki)
        _rules_file(tmp_path, monkeypatch, "tertiary")
        _asked(wiki, base)
    stored = load(wiki.root, "ruff")["claims"]
    assert stored and all(c["weak"] for c in stored.values()), "the saved rating changed"
    lines = _weak_lines(wiki)
    assert len(lines) == len(stored) == 1, lines
    assert lines[0].startswith(rating.weak_key(next(iter(stored)))) and "tertiary" in lines[0]


def test_a_rule_change_tertiary_to_secondary_removes_the_weak_line(
    make_server, tmp_path, monkeypatch
):
    wiki = Wiki(tmp_path / "review" / "wiki")
    with make_server(SiteHandler) as base:
        _rules_file(tmp_path, monkeypatch, "tertiary")
        _asked(wiki, base)
        assert len(_weak_lines(wiki)) == 1
        _rules_file(tmp_path, monkeypatch, "secondary")
        _asked(wiki, base)
    stored = load(wiki.root, "ruff")["claims"]
    assert stored and not any(c["weak"] for c in stored.values())
    assert not _weak_lines(wiki)


def test_page_weak_follows_the_rating_save_will_leave_stored(rules):
    old = rating.ClaimRating("a", ("u",), False, "x", 0, "v1")
    new = rating.ClaimRating("a", (), True, "y", 0, "v1")
    stored = {"a": old.to_json()}
    assert page_weak(stored, [new], set()) == set(), "a duplicate never weakens a stored label"
    assert page_weak(stored, [new], {"a"}) == {"a"}, "a claim the page took gets this run's"
    other = rating.ClaimRating("a", (), True, "y", 0, "v2")
    assert page_weak(stored, [other], set()) == {"a"}, "other rules replace the stored label"


# --- 5. the wording, and the editable rule shown as it is -------------------------------


def test_the_old_wording_is_gone_from_the_code_and_the_docs():
    files = [*(ROOT / "src").rglob("*.py"), *(ROOT / "docs").rglob("*.md"), ROOT / "README.md"]
    files = [f for f in files if f.exists()]
    assert len(files) > 5
    for path in files:
        text = path.read_text()
        assert "Weakly supported" not in text, path
        assert "weak source: a blog" not in text, path


def test_the_weak_text_shows_the_configured_rule_not_a_fixed_list(tmp_path):
    own = tmp_path / "s.toml"
    own.write_text('[settings]\nweak_kinds = ["secondary", "tertiary"]\n')
    both = load_rules(own)
    assert weak_rule(both) == "secondary or tertiary" and weak_rule(load_rules()) == "tertiary"
    for text in (
        weak_mark(weak_rule(both)),
        weak_heading(weak_rule(both)),
        weak_question("aaa", "X.", weak_rule(both)),
    ):
        assert "secondary or tertiary" in text and "blogs" not in text and "forums" not in text
    claim = Claim("X.", "https://a.example", "2026-12-28", "paraphrased")
    from research.synth import PlaceReport

    report = PlaceReport("web", digest="d", claims=[claim])
    messages, _ = present_prompt("q?", [report], {claim.id}, weak_rule(both))
    assert "[weak: only sources rated secondary or tertiary back this]" in messages[-1]["content"]


# --- 6. unrated is not the same as rated ------------------------------------------------


def test_a_backer_no_rule_rated_shows_as_unrated_apart_from_a_rated_one(rules):
    blog, unknown, docs = (
        "https://medium.com/@x/post",
        "https://example.com/x",
        "https://docs.astral.sh/ruff/",
    )
    one = rate_claims(
        [("a", FACT, blog), ("b", FACT, unknown)], _rated([blog, unknown], rules), rules
    )["a"]
    assert one.unrated_backers == 1 and not one.weak
    assert one.label.endswith("corroborated by 1 (1 of them unrated)")
    known = rate_claims([("a", FACT, blog), ("b", FACT, docs)], _rated([blog, docs], rules), rules)
    assert known["a"].unrated_backers == 0 and known["a"].label.endswith("corroborated by 1")
    assert known["a"].to_json()["unrated_backers"] == 0, "the stored rating carries it"
    src = rate_source(blog, "", "2026-12-28", rules)
    assert label(src, 2, 1, 1, 0).endswith("corroborated by 2 (1 of them unrated, +1 weak)")


def test_the_follow_ups_are_written_in_the_plan():
    plan = (ROOT / "docs" / "plans" / "2026-12-26-source-rating.md").read_text()
    assert "## Follow-ups from review" in plan
    for need in ("provenance", "retraction", "held-out", "pronis#143"):
        assert need in plan.split("## Follow-ups from review")[1], need
