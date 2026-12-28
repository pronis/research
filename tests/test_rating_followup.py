"""Source rating, review follow-up: contradictions, order, the presenter, rule changes, wording.

Each test names the finding of the review of pull request 17 it closes.
"""

from __future__ import annotations

import itertools
import unicodedata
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
    sync_weak_questions,
    weak_key,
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


def test_only_a_confident_restatement_backs_and_a_paraphrase_is_related(rules):
    blog, news = "https://medium.com/@x/post", "https://www.reuters.com/world/story"
    paraphrase = FACT.replace("replaces", "supersedes")
    restated = unicodedata.normalize("NFD", FACT.upper().replace("RUFF", "Ruff  "))
    for text, backs in ((restated, True), (paraphrase, False)):
        out = rate_claims(
            [("blog", FACT, blog), ("news", text, news)], _rated([blog, news], rules), rules
        )["blog"]
        assert (out.corroborators == (news,)) is backs and out.weak is (not backs)
        assert out.related == (() if backs else (news,))


# The review's counter-examples: each pair shares nearly all its words and says another thing,
# so none may be a confident restatement however the closed list of opposites reads.
UNLISTED_FLIPS = [
    ("Acme acquired Beta in 2024", "Acme divested Beta in 2024"),
    ("The court upheld the ruling", "The court overturned the ruling"),
    ("The bank raised rates this week", "The bank lowered rates this week"),
    ("Parliament voted in favour of the bill", "Parliament voted against the bill"),
    ("The board failed to approve the merger", "The board approved the merger"),
    ("Le tribunal a condamné le maire", "Le tribunal a acquitté le maire"),
    ("Ruff replaces flake8 in the project", "Ruff is replaced by flake8 in the project"),
    ("Prices rose by two percent in May", "Prices rose by five percent in May"),
    ("The summit is held in Brussels", "The summit is held in Paris"),
    ("The vote takes place on Tuesday", "The vote takes place on Wednesday"),
    ("The bank cut rates this week", "The bank hiked rates this week"),
    ("Sales went up in May for Acme", "Sales went down in May for Acme"),
    ("Le conseil a approuvé le plan", unicodedata.normalize("NFD", "Le conseil a rejeté le plan")),
    ("Acme sold Beta to Gamma", "Gamma sold Beta to Acme"),
]


@pytest.mark.parametrize(("a", "b"), UNLISTED_FLIPS)
def test_a_pair_that_only_shares_words_is_never_a_confident_restatement(a, b):
    assert not same_finding(a, b, 0.3) and not same_finding(b, a, 0.3)


def test_short_words_negations_and_accents_count_as_content():
    assert not same_finding("Acme did not buy Beta", "Acme did buy Beta", 0.3)
    assert not same_finding("Il n'a jamais voté ce plan", "Il a voté ce plan", 0.3)
    assert not same_finding("Acme won the bid for Beta", "Acme lost the bid for Beta", 0.3)
    assert not same_finding("Acme cut Beta", "Acme hiked Beta", 0.3), "words of 3 and 4 letters"
    assert same_finding(
        "Le conseil a approuvé", unicodedata.normalize("NFD", "le conseil a approuvé"), 0.3
    )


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
    # the related page sorts first by link, so the link alone would pick it
    related, confident = "https://www.reuters.com/a", "https://www.reuters.com/b"
    other = "Ruff replaces flake8 and Rust is a linter Python"
    for claims in itertools.permutations([("n1", other, related), ("n2", FACT, confident)]):
        out = rate_claims(
            [("b", FACT, blog), *claims], _rated([blog, related, confident], rules), rules
        )["b"]
        assert out.corroborators == (confident,) and out.related == ()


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


def _weak_claims(n):
    return [
        Claim(f"Fact {i}.", f"https://s{i}.example/p", "2026-12-28", "paraphrased")
        for i in range(n)
    ]


def test_the_all_weak_answer_lists_each_taken_finding_once_and_never_a_rejected_one():
    claims = _weak_claims(3)
    rejected = claims[2]
    twice = [*claims[:2], claims[0], rejected]
    ids = {c.id for c in claims}
    digest = weak_list("Bare assertion.", twice, ids, ids - {rejected.id}, "tertiary")
    assert "Bare assertion." not in digest
    assert digest.count("Fact 0.") == 1 and "Fact 1." in digest and "Fact 2." not in digest


def test_the_all_weak_answer_is_capped_by_a_setting_with_and_n_more(monkeypatch):
    claims = _weak_claims(8)
    ids = {c.id for c in claims}
    digest = weak_list("x", claims, ids, ids, "tertiary")
    assert digest.count("reports that") == 5 and digest.endswith("- and 3 more")
    monkeypatch.setenv("PRONIS_RESEARCH_WEAK_LISTED", "2")
    digest = weak_list("x", claims, ids, ids, "tertiary")
    assert digest.count("reports that") == 2 and digest.endswith("- and 6 more")
    monkeypatch.setenv("PRONIS_RESEARCH_WEAK_LISTED", "many")
    assert weak_list("x", claims, ids, ids, "tertiary").count("reports that") == 5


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


# A guard, not a red-first test: before this round the reverse direction was already right.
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


def test_a_weak_line_the_owner_deleted_stays_deleted_until_the_claim_or_its_flag_changes(
    make_server, tmp_path, monkeypatch
):
    wiki = Wiki(tmp_path / "review" / "wiki")
    with make_server(SiteHandler) as base:
        _rules_file(tmp_path, monkeypatch, "tertiary")
        _asked(wiki, base)
        assert len(_weak_lines(wiki)) == 1
        page = wiki.load("ruff")
        page.questions = [q for q in page.questions if not q.startswith("WEAK[")]
        wiki.save(page)
        for _ in range(2):  # an unchanged re-ask, twice
            _asked(wiki, base)
            assert not _weak_lines(wiki), "the deleted line came back on an unchanged re-ask"
        _rules_file(tmp_path, monkeypatch, "secondary")
        _asked(wiki, base)
        assert not _weak_lines(wiki)
        _rules_file(tmp_path, monkeypatch, "tertiary")
        _asked(wiki, base)
        assert len(_weak_lines(wiki)) == 1, "the flag changed back, so the line returns"


def test_a_new_claim_gets_its_weak_line_and_a_held_unchanged_one_does_not():
    held = {"aaa", "bbb"}
    claims = [("aaa", "Old."), ("bbb", "New.")]
    out = sync_weak_questions([], claims, held, held, "tertiary", renew={"bbb"})
    assert [q.startswith(weak_key("bbb")) for q in out] == [True]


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
    assert one.unrated_backers == 1 and one.weak, "an unrated backer never clears a warning"
    assert one.label.endswith("uncorroborated (1 unrated report, not counted)")
    gone = rate_claims([("a", FACT, blog), ("b", FACT, unknown)], _rated([blog], rules), rules)
    assert gone["a"].weak and gone["a"].unrated_backers == 1, "no rating entry is unrated too"
    known = rate_claims([("a", FACT, blog), ("b", FACT, docs)], _rated([blog, docs], rules), rules)
    assert known["a"].unrated_backers == 0 and not known["a"].weak
    assert known["a"].label.endswith("corroborated by 1")
    assert known["a"].to_json()["unrated_backers"] == 0, "the stored rating carries it"
    src = rate_source(blog, "", "2026-12-28", rules)
    assert label(src, 2, 1, 1, 0).endswith(
        "corroborated by 2 (+1 weak, 1 unrated report, not counted)"
    )


def test_the_follow_ups_are_written_in_the_plan():
    plan = (ROOT / "docs" / "plans" / "2026-12-26-source-rating.md").read_text()
    assert "## Follow-ups from review" in plan
    for need in ("provenance", "retraction", "held-out", "pronis#143"):
        assert need in plan.split("## Follow-ups from review")[1], need


# --- 6. trivial spelling differences stay the same finding, contradictions never ---------

TRIVIAL = [
    ("BRUSSELS (Reuters) - The council approved the plan", "The council approved the plan"),
    ("PARIS, Dec 3 (AFP) \u2014 The council approved the plan", "The council approved the plan"),
    ("Tom &amp; Jerry won the 2024 prize", "Tom & Jerry won the 2024 prize"),
    ("It is on", "It is on"),
    ("BRUSSELS (reuters) - The council approved the plan", "The council approved the plan"),
    ("Tom &#38; Jerry won", "Tom &amp; Jerry won"),
]


@pytest.mark.parametrize(("a", "b"), TRIVIAL)
def test_a_trivial_spelling_difference_is_the_same_finding(a, b):
    assert same_finding(a, b, 0.5) and same_finding(b, a, 0.5)


STILL_CONTRADICTIONS = [
    ("Le conseil a approuv\u00e9 le plan", "Le conseil a rejet\u00e9 le plan"),
    ("The U.S. approved the plan", "The U.S. rejected the plan"),
    ("BRUSSELS (Reuters) - The council approved the plan",
     "BRUSSELS (Reuters) - The council rejected the plan"),
    ("BRUSSELS (Reuters) - The council approved the plan", "The council did not approve the plan"),
    ("PARIS, Dec 3 (AFP) \u2014 The council approved 5 plans",
     "PARIS, Dec 3 (AFP) \u2014 The council approved 6 plans"),
    ("BRUSSELS (Reuters) -", "BRUSSELS (Reuters) - The council approved the plan"),
    ("Tom &amp; Jerry won", "Tom & Jerry lost"),
]


@pytest.mark.parametrize(("a", "b"), STILL_CONTRADICTIONS)
def test_a_normalisation_never_turns_a_contradiction_into_the_same_finding(a, b):
    assert not same_finding(a, b, 0.3) and not same_finding(b, a, 0.3)


ACCENT_PAIRS = [
    ("m\u00e1", "m\u1ea3"), ("\u304b", "\u304c"), ("\u0439", "\u0438"), ("papá", "papa"),
    ("B\u00e4r", "Bar"), ("sch\u00f6n", "schon"), ("o\u00f9", "ou"), ("s\u00fbr", "sur"),
    ("caf\u00e9", "cafe"),
]


@pytest.mark.parametrize(("a", "b"), ACCENT_PAIRS)
def test_an_accent_is_never_folded(a, b):
    a, b = f"The word is {a} here", f"The word is {b} here"
    assert related_finding(a, b, 0.3) and not same_finding(a, b, 0.3)


def test_a_dotted_abbreviation_is_not_the_pronoun():
    a, b = "Trump told U.S. to leave", "Trump told us to leave"
    assert not same_finding(a, b, 0.3) and not same_finding(b, a, 0.3)
    assert not same_finding("The U.N. voted", "The un voted", 0.3)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("NASA (Artemis) - launched in 2024", "launched in 2024"),
        ("PARIS (Paris Agreement) - Rome rejected the plan", "Rome rejected the plan"),
    ],
)
def test_a_parenthesis_that_is_not_a_wire_agency_is_content(a, b):
    assert not same_finding(a, b, 0.3) and not same_finding(b, a, 0.3)


def test_a_long_run_of_spaces_folds_fast():
    import time

    start = time.perf_counter()
    for text in ("A" + " " * 50000, " " * 50000 + "A", "A" * 50000, "A (" + " " * 50000):
        rating._fold(text)
    assert time.perf_counter() - start < 0.1


def test_only_an_entity_ending_in_a_semicolon_is_decoded():
    assert rating._fold("a&section=2") == "a&section=2"
    assert rating._fold("a &copy2024") == "a &copy2024"
    assert rating._fold("a &copy; b") == "a \u00a9 b"


def test_an_unknown_entity_name_is_left_as_written():
    # html.unescape alone turns "&notit;" into "\u00acit;" by matching the "not" prefix.
    assert rating._fold("a &notit; b") == "a &notit; b"
    assert rating._fold("a &ampx; b") == "a &ampx; b"
    assert rating._fold("a &#38; b &AMP; c") == "a & b & c"
