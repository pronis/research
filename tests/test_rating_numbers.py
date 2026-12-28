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
    assert second.settled and "Limited support in the sources checked" in second.page.digest
    save(wiki.root, "ruff", second.source_ratings, second.claim_ratings.values(), second.settled)
    stored = load(wiki.root, "ruff")["claims"]
    assert stored and all(c["weak"] for c in stored.values()), "the store says what the page lists"


def _edit(tmp_path, change):
    sources = [_source("https://x.example/a", "v1"), _source("https://y.example/b", "v1")]
    claims = [_claim("v1", False), _claim("v1", False, claim_id="c2")]
    save(tmp_path, "p", sources, claims)
    path = rating.ratings_path(tmp_path, "p")
    data = json.loads(path.read_text())
    change(data)
    path.write_text(json.dumps(data))


def _drop_claim_weak(d):
    del d["claims"]["c1"]["weak"]


def _drop_source_kind(d):
    del d["sources"]["https://x.example/a"]["kind"]


@pytest.mark.parametrize(
    "change, part",
    [
        (_drop_claim_weak, "claims"),
        (_drop_source_kind, "sources"),
        (lambda d: d["claims"]["c1"].update(corroborators=None), "claims"),
        (lambda d: d["claims"]["c1"].update(corroborators="abc"), "claims"),
        (lambda d: d["claims"]["c1"].update(weak="no"), "claims"),
        (lambda d: d["claims"]["c1"].update(label=7), "claims"),
        (lambda d: d["sources"]["https://x.example/a"].update(kind=None), "sources"),
        (lambda d: d["claims"].update(c1=[1, 2]), "claims"),
    ],
)
def test_a_hand_edited_entry_is_dropped_with_one_notice_and_the_rest_is_kept(
    tmp_path, capsys, change, part
):
    _edit(tmp_path, change)
    capsys.readouterr()
    stored = load(tmp_path, "p")
    err = capsys.readouterr().err
    path = rating.ratings_path(tmp_path, "p")
    assert err.count("\n") == 1 and "dropped" in err and str(path) in err
    assert "c2" in stored["claims"] and "https://y.example/b" in stored["sources"]
    assert ("c1" not in stored["claims"]) == (part == "claims")
    assert ("https://x.example/a" not in stored["sources"]) == (part == "sources")
    for entry in stored["claims"].values():
        assert rating._strength(entry)  # a kept entry never raises


def test_a_null_corroborators_entry_does_not_kill_ask_after_the_page_is_written(tmp_path):
    _edit(tmp_path, lambda d: d["claims"]["c1"].update(corroborators=None))
    save(tmp_path, "p", [_source("https://x.example/a", "v1")], [_claim("v1", False)])
    stored = load(tmp_path, "p")["claims"]["c1"]
    assert stored["corroborators"] == [], "this run's rating replaced the damaged entry"


def test_a_ratings_file_that_is_not_json_is_still_a_ratings_error(tmp_path):
    save(tmp_path, "p", [_source("https://x.example/a", "v1")], [_claim("v1", False)])
    rating.ratings_path(tmp_path, "p").write_text("{nope")
    with pytest.raises(RatingsError):
        load(tmp_path, "p")


# --- rule order ------------------------------------------------------------------------


BLOGS = [
    "https://blog.github.com/2025-01-01-x/",
    "https://blog.pypi.org/posts/2025-01-x/",
    "https://blog.readthedocs.com/x/",
    "https://blog.python.org/2025/01/x.html",
    "https://github.blog/changelog/2025-01-01-x/",
    "https://stackoverflow.blog/2025/01/01/x/",
    "https://www.example.org/blogs/some-post",
]


@pytest.mark.parametrize("url", BLOGS)
def test_a_blog_address_is_tertiary_even_on_a_host_whose_docs_are_primary(url, rules):
    assert classify(url, rules)[0] == "tertiary"


def test_blog_europa_eu_is_primary_only_through_its_own_explicit_rule(rules):
    assert BLOGS
    assert classify("https://blog.europa.eu/news/x", rules)[0] == "primary"
    explicit = [i for i, r in enumerate(rules.rules) if r.get("host") == "europa.eu"]
    explicit = [i for i in explicit if rules.rules[i].get("host_prefix")]
    loose = [i for i, r in enumerate(rules.rules) if r.get("host_prefix") and "host" not in r]
    assert explicit and loose and explicit[0] < loose[0], "the named host sits above the loose rule"


def test_a_page_whose_path_says_blog_keeps_a_government_hosts_kind(rules):
    assert classify("https://www.gov.uk/blog/x", rules)[0] == "primary"


def test_path_only_rules_come_last(rules):
    pathonly = [i for i, r in enumerate(rules.rules) if "host" not in r and "host_prefix" not in r]
    hosted = [i for i, r in enumerate(rules.rules) if "host" in r]
    assert pathonly and hosted and min(pathonly) > max(hosted)


def test_the_lent_weak_suffix_is_the_literal_contexts_guest_answer_pins():
    from research.plugin import LENT_WEAK

    assert LENT_WEAK == " (Limited support in the sources checked: an opinion)"


# --- exact big numbers, currency suffix, ambiguous groups ------------------------------


def _value(text):
    quantities, _ = rating._asserts(text)
    assert len(quantities) == 1
    return next(iter(quantities))


def test_numbers_past_28_digits_stay_exact():
    assert _value("9" * 30 + " items")[0] == "9" * 30
    assert _value("9" * 30 + " items") != _value("9" * 29 + "8 items")
    assert _value("12345678901234567890123456789 b") == ("12345678901234567890123456789", "b")
    big = "12345678901234567890123456789"
    assert _value(f"{big} million b")[0] == big + "000000"
    assert not same_finding(f"it stores {'9' * 30} bytes", f"it stores {'9' * 29}8 bytes", T)


def test_a_decimal_is_read_from_its_text_never_through_a_float():
    assert _value("0.1 s") == ("0.1", "s")
    assert _value("1234567890.123456789 s") == ("1234567890.123456789", "s")
    assert _value("0.30000000000000004 s")[0] == "0.30000000000000004"


@pytest.mark.parametrize(
    "a, b", [("10€", "€10"), ("10 €", "€10"), ("10$", "$10"), ("10 $", "10 USD")]
)
def test_a_currency_symbol_after_the_number_is_the_same_quantity(a, b):
    assert _value(a) == _value(b)
    assert _value("10€") != _value("$10")


@pytest.mark.parametrize(
    "text, quantities",
    [("Buy 2 €5 items", {("2", ""), ("5", "eur")}), ("10 $20", {("10", ""), ("20", "usd")})],
)
def test_a_symbol_before_the_next_number_stays_with_that_number(text, quantities):
    assert set(rating._asserts(text)[0]) == quantities


@pytest.mark.parametrize(
    "text, other", [("1.000 items", "1 items"), ("1.000 users", "1000 users"), ("2.500 b", "2.5 b")]
)
def test_a_lone_dot_with_three_digits_is_ambiguous_and_kept_as_written(text, other):
    assert _value(text)[0] == text.split()[0], "neither 1 nor 1000: the raw text is compared"
    assert _value(text) != _value(other)
    assert not same_finding("the repo has " + text, "the repo has " + other, T)


def test_a_decimal_that_is_not_a_group_of_three_stays_a_number():
    assert _value("10.0 s") == _value("10 s")
    assert _value("0.500 s")[0] == "0.5", "a leading zero is a decimal, not a thousands group"
    assert _value("1.5 s") == ("1.5", "s")
