"""Wiki rows in OpenJarvis's KnowledgeStore: provenance, tier ranking, the inferred cut."""

from __future__ import annotations

import pytest
from openjarvis.connectors.store import KnowledgeStore

from hai_research.kb import TIER_SOURCE, TIER_WIKI, index_page, index_source, retrieve
from hai_research.taint import TAINT
from hai_research.wiki import INFERRED, Page, make_claim

DOCS = "https://docs.example.org/releases"
SOURCE_TEXT = "Version 3.13 was released on October 7, 2024 and ships an experimental JIT compiler."


@pytest.fixture
def store():
    with KnowledgeStore(":memory:") as s:
        yield s


def releases_page() -> Page:
    p = Page(slug="releases", title="Releases", topics=["python"], links=["cpython"])
    p.add(
        make_claim(
            "3.13 ships an experimental JIT compiler",
            source_url=DOCS,
            quote="ships an experimental JIT compiler",
            source_text=SOURCE_TEXT,
            retrieved_at="2026-09-01",
            key="jit",
        )
    )
    p.add(
        make_claim(
            "The JIT compiler will be default in 3.15", retrieved_at="2026-09-01", key="jit-default"
        )
    )
    return p


def test_rows_carry_provenance_tier_grade_and_taint(store):
    assert index_page(store, releases_page(), "python") == 2
    rows = store.retrieve("JIT compiler", top_k=10)
    assert len(rows) == 2
    for r in rows:
        assert r.source == "research:python"
        assert r.metadata["tier"] == TIER_WIKI
        assert r.metadata["grade"] in {"quoted", "inferred"}
        assert r.metadata["page"] == "releases"
        assert r.metadata["taint"] == TAINT
    assert {r.metadata["url"] for r in rows} == {DOCS, ""}


def test_index_deduplicates_by_searching_first(store):
    p = releases_page()
    assert index_page(store, p, "python") == 2
    assert index_page(store, p, "python") == 0
    assert store.count() == 2
    assert index_source(store, "python", url=DOCS, text=SOURCE_TEXT, retrieved_at="2026-09-01")
    again = index_source(store, "python", url=DOCS, text=SOURCE_TEXT, retrieved_at="2026-09-02")
    assert again is None
    assert store.count() == 3


def test_superseded_claims_leave_the_index(store):
    p = releases_page()
    index_page(store, p, "python")
    newer = make_claim(
        "3.13 ships a JIT compiler behind a build flag",
        source_url=DOCS,
        quote="ships an experimental JIT compiler",
        source_text=SOURCE_TEXT,
        retrieved_at="2026-09-03",
        authority=1,
        key="jit",
    )
    p.add(newer)
    index_page(store, p, "python")
    texts = {r.content for r in store.retrieve("JIT compiler", top_k=10)}
    assert "3.13 ships an experimental JIT compiler" not in texts
    assert newer.text in texts


def test_derived_page_never_outranks_its_own_evidence(store):
    # The claim repeats the evidence's words, so BM25 alone scores the shorter
    # claim above the longer source. The tier rule must put the source first.
    index_page(store, releases_page(), "python")
    index_source(store, "python", url=DOCS, text=SOURCE_TEXT, retrieved_at="2026-09-01")
    raw = store.retrieve("experimental JIT compiler", top_k=10)
    assert raw[0].metadata["tier"] == TIER_WIKI, "precondition: BM25 alone ranks the page first"
    ranked = retrieve(store, "experimental JIT compiler", top_k=10)
    assert ranked[0].metadata["tier"] == TIER_SOURCE
    assert ranked[0].content == SOURCE_TEXT
    assert all(r.metadata["tier"] == TIER_WIKI for r in ranked[1:])


def test_inferred_claims_never_feed_wiki_generation(store):
    index_page(store, releases_page(), "python")
    plain = retrieve(store, "JIT compiler", top_k=10)
    assert any(r.metadata["grade"] == INFERRED for r in plain)
    guarded = retrieve(store, "JIT compiler", top_k=10, for_wiki_generation=True)
    assert guarded and all(r.metadata["grade"] != INFERRED for r in guarded)
    # A query only the inferred claim answers returns nothing rather than the inferred row.
    # The store ORs the terms, so the query carries only words no other row holds.
    only_inferred = retrieve(store, "default 15", top_k=10)
    assert only_inferred and all(r.metadata["grade"] == INFERRED for r in only_inferred)
    assert retrieve(store, "default 15", for_wiki_generation=True) == []
