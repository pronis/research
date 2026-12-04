"""Stage 2 wiki engine on synthetic pages: grading, supersession, contradiction, lint."""

from __future__ import annotations

import dataclasses

import pytest

from pronis_research.wiki import (
    DISPUTED,
    INFERRED,
    PARAPHRASED,
    QUOTED,
    STALE,
    Claim,
    Outcome,
    Page,
    Wiki,
    grade,
    make_claim,
    parse,
    plan_reverification,
    render,
    reverify,
)

DOCS = "https://docs.example.org/releases"
SOURCE_TEXT = "Version 3.13 was released on October 7, 2024. It ships a JIT."


def page(**kw) -> Page:
    base = dict(slug="releases", title="Releases", topics=["python"], links=["cpython"])
    return Page(**{**base, **kw})


def test_grade_is_mechanical_and_no_confidence_field_exists():
    assert grade(DOCS, "released on October 7, 2024", SOURCE_TEXT) == QUOTED
    assert grade(DOCS, "released in autumn", SOURCE_TEXT) == PARAPHRASED
    assert grade(DOCS, None, None) == PARAPHRASED
    assert grade(None, "released on October 7, 2024", SOURCE_TEXT) == INFERRED
    assert "confidence" not in {f.name for f in dataclasses.fields(Claim)}
    with pytest.raises(ValueError):
        Claim("x", grade=QUOTED, source_url=DOCS)  # no verbatim span


def test_supersession_round_trip(tmp_path):
    wiki = Wiki(tmp_path / "review")
    old = make_claim(
        "Latest release is 3.12", source_url=DOCS, retrieved_at="2026-01-10", key="latest"
    )
    new = make_claim(
        "Latest release is 3.13",
        source_url=DOCS,
        quote="Version 3.13 was released",
        source_text=SOURCE_TEXT,
        retrieved_at="2026-09-01",
        key="latest",
    )
    p = page()
    assert wiki.ingest(p, [old], on="2026-01-10") == [Outcome.ADDED]
    assert wiki.ingest(p, [new], on="2026-09-01") == [Outcome.SUPERSEDED]
    assert wiki.ingest(p, [new]) == [Outcome.DUPLICATE]

    loaded = wiki.load("releases")
    assert [c.text for c in loaded.claims] == ["Latest release is 3.13"]
    assert loaded.claims[0].grade == QUOTED
    assert loaded.claims[0].quote == "Version 3.13 was released"
    assert len(loaded.history) == 1
    assert loaded.history[0].claim.text == "Latest release is 3.12"
    assert loaded.history[0].by == new.id
    assert loaded.history[0].on == "2026-09-01"
    assert loaded.updated == "2026-09-01"
    assert render(loaded) == render(p)
    assert wiki.path("releases").read_text().startswith("---\ntitle: Releases\ntype: topic\n")


def test_older_lower_grade_claim_is_filed_not_promoted():
    p = page()
    strong = make_claim("A", source_url=DOCS, retrieved_at="2026-09-01", key="k", authority=2)
    weak = make_claim("B", source_url=DOCS, retrieved_at="2026-01-01", key="k", authority=1)
    p.add(strong)
    assert p.add(weak) == Outcome.REJECTED
    assert [c.text for c in p.claims] == ["A"]
    assert p.history[0].claim.text == "B" and p.history[0].by == strong.id


def test_contradiction_is_surfaced_not_erased(tmp_path):
    wiki = Wiki(tmp_path / "review")
    p = page()
    # Older but quoted from a more authoritative source vs newer paraphrase from a lesser one:
    # the axes disagree, so no auto-resolution is allowed.
    a = make_claim(
        "3.13 ships a JIT",
        source_url=DOCS,
        quote="It ships a JIT.",
        source_text=SOURCE_TEXT,
        retrieved_at="2026-03-01",
        authority=2,
        key="jit",
    )
    b = make_claim(
        "3.13 has no JIT",
        source_url="https://blog.example.net/p",
        retrieved_at="2026-09-01",
        key="jit",
    )
    assert wiki.ingest(p, [a, b]) == [Outcome.ADDED, Outcome.DISPUTED]
    loaded = wiki.load("releases")
    assert {c.text for c in loaded.claims} == {"3.13 ships a JIT", "3.13 has no JIT"}
    assert all(c.status == DISPUTED for c in loaded.claims)
    assert loaded.history == []
    assert len(loaded.questions) == 1
    assert f"^c-{a.id}" in loaded.questions[0] and f"^c-{b.id}" in loaded.questions[0]
    assert "Re-verify" in loaded.questions[0]
    assert "## Open questions" in wiki.path("releases").read_text()


def test_wikilinks_are_mandatory(tmp_path):
    wiki = Wiki(tmp_path / "review")
    with pytest.raises(ValueError):
        wiki.save(page(links=[]))


def test_frontmatter_is_ai_first_and_parses_back():
    p = page(digest="The owner's two-line digest.", created="2026-08-01", updated="2026-08-02")
    fact = make_claim("Fact", source_url=DOCS, retrieved_at="2026-08-02", authority=1)
    p.add(fact, on="2026-08-02")
    text = render(p)
    head = text.split("\n---\n")[0]
    for key in ("title", "type", "topics", "status", "created", "updated", "sources", "links"):
        assert f"\n{key}: " in head
    assert f'sources: ["{DOCS}"]' in head
    assert 'links: ["[[cpython]]"]' in head
    back = parse(text, "releases")
    assert back.digest == "The owner's two-line digest."
    assert back.created == "2026-08-01" and back.updated == "2026-08-02"
    assert back.claims == p.claims and back.links == ["cpython"]


def test_lint_finds_orphans_dead_links_missing_links_and_age(tmp_path):
    wiki = Wiki(tmp_path / "review")
    hub = page(slug="hub", title="Hub", links=["leaf", "ghost"], updated="2026-01-01")
    leaf = page(slug="leaf", title="Leaf", links=["hub"], updated="2026-09-01")
    wiki.save(hub)
    wiki.save(leaf)
    # A page with no links cannot be saved through the wiki; write one by hand as damage.
    wiki.path("loner").write_text(render(page(slug="loner", title="Loner", updated="2026-09-01"))
    .replace('links: ["[[cpython]]"]', "links: []").replace("- [[cpython]]\n", ""))

    findings = wiki.lint(as_of="2026-09-04", max_age_days=90, token_budget=10_000)
    kinds = {(f.slug, f.kind) for f in findings}
    assert ("hub", "dead_link") in kinds
    assert ("loner", "no_links") in kinds
    assert ("loner", "orphan") in kinds
    assert ("hub", "stale") in kinds
    assert ("leaf", "orphan") not in kinds and ("hub", "orphan") not in kinds
    assert wiki.load("hub").status == STALE
    assert wiki.load("leaf").status == "current"
    # The cheap pass is idempotent on age: a page already stale is not re-flagged.
    assert ("hub", "stale") not in {(f.slug, f.kind) for f in wiki.lint(as_of="2026-09-04")}


def test_lint_flags_oversize_pages(tmp_path):
    wiki = Wiki(tmp_path / "review")
    wiki.save(page(digest="word " * 400))
    findings = [f for f in wiki.lint(token_budget=100) if f.kind == "oversize"]
    assert findings
    # Same size lint R4 vets skills with (vetter.size_violation): exact overage, named budget.
    assert "budget 100" in findings[0].detail and "over by" in findings[0].detail
    assert not any(f.kind == "oversize" for f in wiki.lint(token_budget=10_000))


def test_seen_log_dedupes_the_same_finding_across_separate_runs(tmp_path):
    root = tmp_path / "review"
    claim = make_claim("Python 3.13 ships a JIT", source_url=DOCS, key="jit")
    wiki_a = Wiki(root)
    assert wiki_a.ingest(page(), [claim]) == [Outcome.ADDED]

    # A fresh Wiki over the same directory, loading the page back from disk,
    # simulates a second, later run rather than reusing in-memory state.
    wiki_b = Wiki(root)
    reloaded = wiki_b.load("releases")
    repeated = make_claim(
        "Python 3.13 ships a JIT", source_url=DOCS, key="jit", retrieved_at="2026-09-05"
    )
    assert wiki_b.ingest(reloaded, [repeated]) == [Outcome.DUPLICATE]
    assert len(wiki_b.load("releases").claims) == 1


def test_seen_log_does_not_suppress_a_genuinely_new_finding(tmp_path):
    wiki = Wiki(tmp_path / "review")
    first = make_claim("Python 3.13 ships a JIT", source_url=DOCS, key="jit")
    second = make_claim("Python 3.13 removed the GIL", source_url=DOCS, key="gil")
    assert wiki.ingest(page(), [first, second]) == [Outcome.ADDED, Outcome.ADDED]


def test_seen_log_dedupes_a_keyless_claim(tmp_path):
    # No key and no source_url: today's _predecessor requires a key, so
    # nothing but byte-identical text stops this from being added forever.
    wiki = Wiki(tmp_path / "review")
    claim = make_claim("Someone mentioned 3.14 is coming")
    repeat = make_claim("  someone MENTIONED 3.14 is coming  ")
    assert claim.key is None and repeat.key is None
    assert wiki.ingest(page(), [claim]) == [Outcome.ADDED]
    assert wiki.ingest(wiki.load("releases"), [repeat]) == [Outcome.DUPLICATE]
    assert len(wiki.load("releases").claims) == 1


def test_reverification_is_estimated_not_run():
    p = page()
    p.add(make_claim("a", source_url=DOCS, key="a"))
    p.add(make_claim("b", source_url=DOCS, key="b"))
    p.add(make_claim("c", source_url="https://other.example.org", key="c"))
    p.add(make_claim("d (nothing to re-fetch)", key="d"))
    est = plan_reverification([p], seconds_per_fetch=3.0, tokens_per_claim=1000)
    assert (est.claims, est.fetches, est.est_seconds, est.est_tokens) == (3, 2, 6.0, 3000)
    with pytest.raises(NotImplementedError):
        reverify([p])
