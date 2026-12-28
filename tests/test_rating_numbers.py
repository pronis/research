"""Source rating, round three: stale labels, rule order.

A wrong stored label can be cleared by the next run.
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
    save,
)

T = 0.3


@pytest.fixture
def rules():
    return load_rules()


# --- a stored label that is wrong can be cleared -----------------------------------------


def _claim(version, weak, claim_id="c1"):
    return ClaimRating(claim_id, weak, f"label {version} {weak}", version)


def _source(url, version, kind="primary"):
    return SourceRating(url, "x.example", kind, "rule", "2025", "url", "2026-12-26", False, version)


def test_a_rule_fix_replaces_a_stronger_label_stored_under_old_rules(tmp_path):
    save(tmp_path, "p", [_source("https://x.example/a", "v1")], [_claim("v1", False)])
    assert load(tmp_path, "p")["claims"]["c1"]["weak"] is False
    save(tmp_path, "p", [_source("https://x.example/a", "v2", "tertiary")], [_claim("v2", True)])
    stored = load(tmp_path, "p")
    assert stored["claims"]["c1"]["weak"] is True, "a wrong strong label is cleared by new rules"
    assert stored["sources"]["https://x.example/a"]["kind"] == "tertiary", "claim and source agree"


def test_within_one_version_a_weaker_duplicate_still_keeps_the_label(tmp_path):
    save(tmp_path, "p", [], [_claim("v1", False)])
    save(tmp_path, "p", [], [_claim("v1", True)])
    assert load(tmp_path, "p")["claims"]["c1"]["weak"] is False


def test_a_settled_claim_takes_this_runs_label_so_page_and_store_agree(tmp_path):
    save(tmp_path, "p", [], [_claim("v1", False)])
    save(tmp_path, "p", [], [_claim("v1", True)], settled={"c1"})
    assert load(tmp_path, "p")["claims"]["c1"]["weak"] is True


def test_the_rules_version_follows_the_effective_rules(rules):
    import dataclasses

    version = rating.rules_version(rules)
    assert version and version == rating.rules_version(load_rules())
    assert version != rating.rules_version(dataclasses.replace(rules, old_years=9))
    assert version != rating.rules_version(dataclasses.replace(rules, rules=rules.rules[1:]))
    source = rating.rate_source("https://example.org/a", "", "2026-12-26", rules)
    assert source.rules_version == version


def test_restore_then_re_ask_stores_the_label_the_page_lists(make_server, tmp_path):
    from research.wiki import Wiki

    from .test_rating import SiteHandler
    from .test_rating_review import _two_site_run

    wiki = Wiki(tmp_path / "review" / "wiki")
    with make_server(SiteHandler) as base:
        first = _two_site_run(base, wiki, ["/docs/ruff"])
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
    assert second.claim_ratings and all(stored[cid]["weak"] for cid in second.claim_ratings), (
        "the store says what the page lists"
    )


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


def test_a_rating_stored_before_the_clearing_was_removed_is_replaced_by_the_next_run(tmp_path):
    # An entry written before the clearing step was removed: it still
    # carries the old keys and was rated under the old rules version.
    save(tmp_path, "p", [_source("https://x.example/a", "old")], [_claim("old", False)])
    path = rating.ratings_path(tmp_path, "p")
    data = json.loads(path.read_text())
    data["claims"]["c1"].update(legacy_list=["https://y.example/b"], legacy_count=0)
    path.write_text(json.dumps(data))
    assert load(tmp_path, "p")["claims"]["c1"]["weak"] is False, "the old file still loads"
    save(tmp_path, "p", [_source("https://x.example/a", "new", "tertiary")], [_claim("new", True)])
    stored = load(tmp_path, "p")["claims"]["c1"]
    assert stored["weak"] is True and "legacy_list" not in stored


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


