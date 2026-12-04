"""The presentation sink: a wiki page as a Spec 1 a2ui.panel payload."""

from __future__ import annotations

import pytest

from pronis_research.panel import COMPONENTS, PANEL_EVENT, PanelError, custom_event, panel, validate
from pronis_research.wiki import DISPUTED, Claim, Page


def a_page() -> Page:
    return Page(
        slug="ruff",
        title="ruff",
        links=["Linting"],
        digest="One Rust binary in place of flake8 and isort.",
        claims=[
            Claim(text="Ruff is written in Rust.", source_url="http://example.test/a",
                  grade="quoted", quote="written in Rust", retrieved_at="2026-09-04"),
            Claim(text="It replaced isort.", source_url="http://example.test/b",
                  grade="paraphrased", retrieved_at="2026-09-04"),
        ],
        questions=["UNVERIFIED: Most teams run it on save. — verify or drop it."],
    )


def nodes(payload, component):
    found = [payload] if payload.get("component") == component else []
    for child in payload.get("children", []):
        found += nodes(child, component)
    return found


def test_a_page_renders_as_a_valid_catalog_payload():
    payload = panel(a_page())
    assert payload["component"] == "panel"
    assert validate(payload) == []
    assert [n["props"]["text"] for n in nodes(payload, "heading")][0] == "ruff"


def test_every_component_and_prop_emitted_is_in_the_catalog():
    payload = panel(a_page(), confidence={a_page().claims[0].id: 0.86})
    for component, props in COMPONENTS.items():
        for node in nodes(payload, component):
            assert set(node.get("props", {})) <= set(props)


def test_each_cited_claim_carries_its_source_and_evidence_grade():
    claims = nodes(panel(a_page()), "claim")
    assert [c["props"]["source"] for c in claims[:2]] == [
        "http://example.test/a",
        "http://example.test/b",
    ]
    badges = [b["props"]["text"] for c in claims[:2] for b in nodes(c, "badge")]
    assert badges == ["quoted", "paraphrased"]


def test_confidence_is_shown_when_the_model_annotated_one_and_absent_otherwise():
    page = a_page()
    payload = panel(page, confidence={page.claims[0].id: 0.857})
    first, second = nodes(payload, "claim")[:2]
    assert first["props"]["confidence"] == 0.86
    assert "conf 0.86" in [b["props"]["text"] for b in nodes(first, "badge")]
    assert "confidence" not in second["props"]


def test_an_unverified_open_question_is_flagged_not_dropped():
    unverified = [c for c in nodes(panel(a_page()), "claim") if c["props"].get("unverified")]
    assert len(unverified) == 1
    assert "Most teams run it on save." in nodes(unverified[0], "text")[0]["props"]["text"]
    assert [b["props"]["text"] for b in nodes(unverified[0], "badge")] == ["UNVERIFIED"]
    assert "UNVERIFIED:" not in nodes(unverified[0], "text")[0]["props"]["text"]


def test_a_disputed_claim_says_so_on_its_badge():
    page = a_page()
    page.claims[0] = Claim(text="t", source_url="http://example.test/a", grade="paraphrased",
                           status=DISPUTED)
    assert "paraphrased · disputed" in [b["props"]["text"] for b in nodes(panel(page), "badge")]


def test_a_page_with_no_claims_still_renders():
    assert validate(panel(Page(slug="empty", title="empty", links=["Hub"]))) == []


def test_the_envelope_is_the_spec_1_custom_event():
    event = custom_event(a_page())
    assert event["name"] == PANEL_EVENT == "a2ui.panel"
    assert validate(event["value"]) == []


@pytest.mark.parametrize(
    "bad",
    [
        {"component": "table"},
        {"component": "panel", "children": [{"component": "claim", "props": {"colour": "red"}}]},
        {"component": "panel", "children": [{"component": "badge", "props": {"text": 3}}]},
        {"component": "panel", "children": [{"component": "claim",
                                             "props": {"confidence": 1.4}}]},
        {"component": "panel", "children": [{"component": "claim",
                                             "props": {"unverified": "yes"}}]},
        {"component": "panel", "children": ["not a node"]},
    ],
)
def test_the_schema_catches_what_the_cockpit_would_only_show_as_unknown(bad):
    assert validate(bad)
    with pytest.raises(PanelError):
        from pronis_research.panel import assert_panel

        assert_panel(bad)
