"""Source rating, round three: numbers that are not numbers, units, stale labels, rule order.

A claim holding a version, an address or a European number must never stop a run, two
different big numbers never compare equal, and a wrong stored label can be cleared.
"""

from __future__ import annotations

import json
import shutil

import pytest

from research import rating
from research.rating import (
    ClaimRating,
    RatingsError,
    SourceRating,
    classify,
    load,
    load_rules,
    same_finding,
    save,
)

T = 0.3


@pytest.fixture
def rules():
    return load_rules()


# --- numbers --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "a, b, same",
    [
        ("ruff 0.1.2 supports streaming output", "ruff 0.1.2 supports streaming output", True),
        ("ruff 0.1.2 supports streaming output", "ruff 0.1.3 supports streaming output", False),
        ("the host is 10.0.0.1 for streaming", "the host is 10.0.0.2 for streaming", False),
        ("the host is 10.0.0.1 for streaming", "the host is 10.0.0.1 for streaming", True),
        ("the fee is 1.000,5 euros per month", "the fee is 1.000,5 euros per month", True),
        ("the fee is 1.000,5 euros per month", "the fee is 1.000,6 euros per month", False),
        ("it lists 1,2,3 items per page", "it lists 1,2,3 items per page", True),
        ("it lists 1,2,3 items per page", "it lists 1,2,4 items per page", False),
    ],
)
def test_a_version_an_address_or_a_european_number_never_raises(a, b, same):
    assert same_finding(a, b, T) is same


@pytest.mark.parametrize(
    "a, b, same",
    [
        ("the index holds 12,345,678 documents", "the index holds 12,345,679 documents", False),
        ("the index holds 12345678 documents", "the index holds 12,345,678 documents", True),
        ("the index holds 1,000 documents", "the index holds 1000.0 documents", True),
        ("the index holds 10 documents", "the index holds 10.0 documents", True),
        ("it weighs 0.30000001 grams total", "it weighs 0.30000002 grams total", False),
    ],
)
def test_numbers_compare_exactly_not_to_six_digits(a, b, same):
    assert same_finding(a, b, T) is same


@pytest.mark.parametrize(
    "a, b, same",
    [
        ("the licence lasts 5 years for users", "the licence lasts 5-year for users", True),
        ("the link moves 10 MB/s for users", "the link moves 10 MB for users", False),
        ("the link moves 10 MB/s for users", "the link moves 10 GB/s for users", False),
        ("the wall is 10 mm thick here", "the wall is 10 cm thick here", False),
        ("the wall is 10 cm thick here", "the wall is 10 km thick here", False),
        ("the room holds 20 °C overall", "the room holds 20 °F overall", False),
        ("the price is $10 for access", "the price is 10 USD for access", True),
        ("the price is $10 for access", "the price is €10 for access", False),
        ("the price is €10 for access", "the price is 10 euros for access", True),
        ("the shift is -5 degrees today", "the shift is 5 degrees today", False),
        ("it has 10 million downloads now", "it has 10,000,000 downloads now", True),
        ("it has 10 billion downloads now", "it has 10 bn downloads now", True),
        ("it has 10 million downloads now", "it has 10 billion downloads now", False),
        ("it has 3 thousand downloads now", "it has 3000 downloads now", True),
    ],
)
def test_units_rates_currency_and_magnitudes(a, b, same):
    assert same_finding(a, b, T) is same


def test_ordinary_nouns_are_not_units():
    names = {g[0] for g in rating._unit_groups()}
    assert names and not names & {"user", "star", "core", "thread", "token", "parameter"}


# --- a stored label that is wrong can be cleared -----------------------------------------


def _claim(version, weak, backers=0, claim_id="c1"):
    return ClaimRating(
        claim_id, tuple(f"https://s{i}.example/p" for i in range(backers)), weak,
        f"label {version} {weak} {backers}", 0, version,
    )


def _source(url, version, kind="primary"):
    return SourceRating(url, "x.example", kind, "rule", "2025", "url", "2026-12-26", False, version)


def test_a_rule_fix_replaces_a_stronger_label_stored_under_old_rules(tmp_path):
    save(tmp_path, "p", [_source("https://x.example/a", "v1")], [_claim("v1", False, 2)])
    assert load(tmp_path, "p")["claims"]["c1"]["weak"] is False
    save(tmp_path, "p", [_source("https://x.example/a", "v2", "tertiary")], [_claim("v2", True)])
    stored = load(tmp_path, "p")
    assert stored["claims"]["c1"]["weak"] is True, "a wrong strong label is cleared by new rules"
    assert stored["sources"]["https://x.example/a"]["kind"] == "tertiary", "claim and source agree"


def test_within_one_version_a_weaker_duplicate_still_keeps_the_label(tmp_path):
    save(tmp_path, "p", [], [_claim("v1", False, 2)])
    save(tmp_path, "p", [], [_claim("v1", True)])
    assert load(tmp_path, "p")["claims"]["c1"]["weak"] is False


def test_a_settled_claim_takes_this_runs_label_so_page_and_store_agree(tmp_path):
    save(tmp_path, "p", [], [_claim("v1", False, 2)])
    save(tmp_path, "p", [], [_claim("v1", True)], settled={"c1"})
    assert load(tmp_path, "p")["claims"]["c1"]["weak"] is True


def test_the_rules_version_follows_the_effective_rules(rules):
    import dataclasses

    version = rating.rules_version(rules)
    assert version and version == rating.rules_version(load_rules())
    assert version != rating.rules_version(dataclasses.replace(rules, similar=0.9))
    assert version != rating.rules_version(dataclasses.replace(rules, rules=rules.rules[1:]))
    source = rating.rate_source("https://example.org/a", "", "2026-12-26", rules)
    assert source.rules_version == version


def test_restore_then_re_ask_stores_the_label_the_page_lists(make_server, tmp_path):
    from research.wiki import Wiki

    from .test_rating import SiteHandler
    from .test_rating_review import _two_site_run

    wiki = Wiki(tmp_path / "review" / "wiki")
    with make_server(SiteHandler) as base:
        first = _two_site_run(base, wiki, ["/blog/ruff", "/docs/ruff"])
        save(wiki.root, "ruff", first.source_ratings, first.claim_ratings.values(), first.settled)
        assert not any(c["weak"] for c in load(wiki.root, "ruff")["claims"].values())
        # `restore` puts back one path: the page (and the seen-claims ledger, in git beside
        # it) go back to before the claim, its ratings file stays.
        wiki.path("ruff").unlink()
        shutil.rmtree(wiki.root / ".seen")
        wiki = Wiki(wiki.root)
        second = _two_site_run(base, wiki, ["/blog/ruff"])
    assert second.settled and "Weakly supported" in second.page.digest
    save(wiki.root, "ruff", second.source_ratings, second.claim_ratings.values(), second.settled)
    stored = load(wiki.root, "ruff")["claims"]
    assert stored and all(c["weak"] for c in stored.values()), "the store says what the page lists"


def test_a_hand_edited_entry_missing_a_key_is_a_ratings_error(tmp_path):
    save(tmp_path, "p", [_source("https://x.example/a", "v1")], [_claim("v1", False)])
    path = rating.ratings_path(tmp_path, "p")
    data = json.loads(path.read_text())
    del data["claims"]["c1"]["weak"]
    path.write_text(json.dumps(data))
    with pytest.raises(RatingsError):
        load(tmp_path, "p")
    data["claims"]["c1"] = {"weak": False, "corroborators": [], "label": "x"}
    del data["sources"]["https://x.example/a"]["kind"]
    path.write_text(json.dumps(data))
    with pytest.raises(RatingsError):
        load(tmp_path, "p")


# --- rule order ------------------------------------------------------------------------


def test_a_blog_subdomain_of_a_listed_host_goes_by_the_host_rule(rules):
    assert classify("https://blog.europa.eu/news/x", rules)[0] == "primary"


def test_host_prefix_and_path_only_rules_come_last(rules):
    loose = [("host" not in r) for r in rules.rules]
    assert rules.rules and any(loose) and not all(loose)
    first = loose.index(True)
    assert all(loose[first:]), "after the first rule without a host, none has one"


def test_the_lent_weak_suffix_is_the_literal_contexts_guest_answer_pins():
    from research.plugin import LENT_WEAK

    assert LENT_WEAK == " (weak source: a blog, forum or post; an opinion)"
