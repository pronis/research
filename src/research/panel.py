"""The presentation sink: any wiki page as an A2UI panel payload.

Spec 5 makes presentation an output mode, not a stage — "make a presentation of
what you learned" is this same pipeline with a different sink. Spec 1 carries
the payload as ``CUSTOM {name:"a2ui.panel", value:<A2UI JSON>}``, rendered by
the surface through its component catalog; an unknown component type renders
there as a visible ``a2ui-unknown`` marker rather than an error, so the shape is
asserted here instead — a malformed panel fails in this repo, where it is fixed,
not in the cockpit, where it is only visible.

``COMPONENTS`` is that catalog's vocabulary restated as a contract. It is
duplicated deliberately: lanes integrate over the frozen specs at runtime, never
over an import across lane directories.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from .rating import WEAK_PREFIX
from .synth import UNVERIFIED
from .wiki import DISPUTED, Page

# WEAK[<claim id>]: text (an older page may carry the id-less WEAK: form)
_WEAK_LINE = re.compile(rf"{WEAK_PREFIX}(?:\[[0-9a-f]+\])?: ")

PANEL_EVENT = "a2ui.panel"

# component -> its allowed props, each with the type the surface expects.
COMPONENTS: dict[str, dict[str, type | tuple[type, ...]]] = {
    "panel": {},
    "heading": {"text": str},
    "text": {"text": str},
    "list": {},
    "listItem": {},
    "claim": {"confidence": (int, float), "unverified": bool, "source": str},
    "badge": {"text": str},
}


class PanelError(Exception):
    """The payload would not render as the surface's catalog defines it."""


def validate(payload: Any, *, path: str = "panel") -> list[str]:
    """Every way this payload departs from the catalog, in one pass."""
    if not isinstance(payload, dict):
        return [f"{path}: not an object"]
    errors: list[str] = []
    component = payload.get("component")
    if component not in COMPONENTS:
        return [f"{path}: unknown component {component!r}"]
    allowed = COMPONENTS[component]
    props = payload.get("props", {})
    if not isinstance(props, dict):
        errors.append(f"{path}: props is not an object")
        props = {}
    for name, value in props.items():
        if name not in allowed:
            errors.append(f"{path}.{name}: not a prop of {component}")
        elif not isinstance(value, allowed[name]) or isinstance(value, bool) is not (
            allowed[name] is bool
        ):
            errors.append(f"{path}.{name}: {value!r} is not {allowed[name]}")
    conf = props.get("confidence")
    if isinstance(conf, int | float) and not isinstance(conf, bool) and not 0.0 <= conf <= 1.0:
        errors.append(f"{path}.confidence: {conf!r} is outside 0..1")
    children = payload.get("children", [])
    if not isinstance(children, list):
        return errors + [f"{path}: children is not a list"]
    for n, child in enumerate(children):
        errors += validate(child, path=f"{path}.{component}[{n}]")
    return errors


def assert_panel(payload: Any) -> dict[str, Any]:
    errors = validate(payload)
    if errors:
        raise PanelError("; ".join(errors))
    return payload


def _node(component: str, props: dict[str, Any] | None = None, children: list | None = None):
    node: dict[str, Any] = {"component": component}
    if props:
        node["props"] = props
    if children:
        node["children"] = children
    return node


def _claim_item(text: str, props: dict[str, Any], badges: list[str]) -> dict[str, Any]:
    body = [_node("text", {"text": text})] + [_node("badge", {"text": b}) for b in badges]
    return _node("listItem", children=[_node("claim", props, body)])


def panel(
    page: Page,
    *,
    confidence: Mapping[str, float] | None = None,
    ratings: Mapping[str, str] | None = None,
    max_claims: int = 12,
) -> dict[str, Any]:
    """A page as the A2UI value of ``CUSTOM {name:"a2ui.panel"}``.

    ``confidence`` is the model's own annotation from a ``ResearchResult`` —
    shown as a badge because the owner reads it, kept off the page itself
    because nothing in the wiki may compare on it. A page without one renders
    its mechanical evidence grade alone, which is the honest default.
    """
    confidence = confidence or {}
    ratings = ratings or {}
    children = [_node("heading", {"text": page.title})]
    if page.digest:
        children.append(_node("text", {"text": page.digest}))
    items = []
    for claim in page.claims[:max_claims]:
        props: dict[str, Any] = {"source": claim.source_url} if claim.source_url else {}
        badges = [claim.grade if claim.status != DISPUTED else f"{claim.grade} · disputed"]
        if claim.id in confidence:
            props["confidence"] = round(float(confidence[claim.id]), 2)
            badges.append(f"conf {props['confidence']:.2f}")
        if claim.id in ratings:
            badges.append(ratings[claim.id])
        items.append(_claim_item(claim.text, props, badges))
    if items:
        children.append(_node("list", children=items))
    questions = [
        _claim_item(q[len(UNVERIFIED) + 2 :], {"unverified": True}, [UNVERIFIED])
        if q.startswith(f"{UNVERIFIED}: ")
        else _node(
            "listItem",
            children=[
                _node("text", {"text": _WEAK_LINE.sub("", q)}),
                _node("badge", {"text": "weak source"}),
            ],
        )
        if _WEAK_LINE.match(q)
        else _node("listItem", children=[_node("text", {"text": q})])
        for q in page.questions
    ]
    if questions:
        children += [
            _node("heading", {"text": "Open questions"}),
            _node("list", children=questions),
        ]
    return assert_panel(_node("panel", children=children))


def custom_event(page: Page, **kwargs: Any) -> dict[str, Any]:
    """The Spec 1 envelope the surface's translator already carries."""
    return {"name": PANEL_EVENT, "value": panel(page, **kwargs)}
