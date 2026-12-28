"""Source rating, review follow-up: contradictions, order, the presenter, rule changes, wording.

Each test names the finding of the review of pull request 17 it closes.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from research import rating
from research.rating import (
    load,
    load_rules,
    page_weak,
    rate_source,
    save,
    sync_weak_questions,
    weak_key,
    weak_question,
    weak_rule,
)
from research.synth import Claim, present_prompt, weak_heading, weak_list, weak_mark
from research.wiki import Wiki

from .test_rating import SiteHandler
from .test_rating_review import SHARED, _two_site_run

ROOT = Path(__file__).parent.parent
T = 0.6


@pytest.fixture
def rules():
    return load_rules()


def _rated(urls, rules):
    return {u: rate_source(u, "", "2026-12-28", rules) for u in urls}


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
    old = rating.ClaimRating("a", False, "x", "v1")
    new = rating.ClaimRating("a", True, "y", "v1")
    stored = {"a": old.to_json()}
    assert page_weak(stored, [new], set()) == set(), "a duplicate never weakens a stored label"
    assert page_weak(stored, [new], {"a"}) == {"a"}, "a claim the page took gets this run's"
    other = rating.ClaimRating("a", True, "y", "v2")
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


def test_the_follow_ups_are_written_in_the_plan():
    plan = (ROOT / "docs" / "plans" / "2026-12-26-source-rating.md").read_text()
    assert "## Follow-ups from review" in plan
    for need in ("provenance", "retraction", "held-out", "model judge", "pronis#143"):
        assert need in plan.split("## Follow-ups from review")[1], need


