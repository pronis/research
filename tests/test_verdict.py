"""The verdict branches on observables only; the in-run trigger re-opens it by count."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hai_research.skills import Library
from hai_research.verdict import (
    Decision,
    Task,
    Verdict,
    audit_line,
    decide,
)
from tests.test_skills import seeded  # noqa: F401

TOOLS = frozenset({"git_tool", "file_read", "file_write"})


@pytest.fixture
def library(seeded: Path) -> Library:  # noqa: F811
    return Library.load(seeded)


def test_can_when_a_skill_matches_and_tools_suffice(library: Library):
    d = decide(Task("t1", "commit this work in git"), library, allowed_tools=TOOLS)
    assert d.verdict is Verdict.CAN
    assert d.skill == "commit-work"
    assert d.score >= 0.25
    assert not d.tools_missing


def test_learn_first_when_no_skill_but_docs_supplied(library: Library):
    task = Task("t2", "configure a caddy reverse proxy", docs=("http://docs.test/caddy",))
    d = decide(task, library, allowed_tools=TOOLS)
    assert d.verdict is Verdict.LEARN_FIRST
    assert d.skill is None
    assert d.docs_supplied


def test_learn_first_when_wiki_covers_the_topic(library: Library):
    d = decide(
        Task("t3", "configure a caddy reverse proxy"),
        library,
        allowed_tools=TOOLS,
        coverage=lambda q: 4,
    )
    assert d.verdict is Verdict.LEARN_FIRST
    assert d.covered == 4


def test_escalate_when_nothing_matches_and_nothing_is_reachable(library: Library):
    d = decide(Task("t4", "configure a caddy reverse proxy"), library, allowed_tools=TOOLS)
    assert d.verdict is Verdict.ESCALATE


def test_escalate_when_the_allow_list_is_short_even_with_a_skill(library: Library):
    d = decide(Task("t5", "commit this work in git"), library, allowed_tools=frozenset())
    assert d.verdict is Verdict.ESCALATE
    assert d.tools_missing == {"git_tool"}
    d = decide(
        Task("t6", "commit this work in git", needs_tools=frozenset({"shell_exec"})),
        library,
        allowed_tools=TOOLS,
    )
    assert d.tools_missing == {"shell_exec"}


def test_model_confidence_is_an_annotation_and_never_moves_the_verdict(library: Library):
    task = Task("t7", "configure a caddy reverse proxy")
    low = decide(task, library, allowed_tools=TOOLS).annotate("model_confidence", 0.01)
    high = decide(task, library, allowed_tools=TOOLS).annotate("model_confidence", 0.99)
    assert low.verdict is high.verdict is Verdict.ESCALATE
    row = json.loads(audit_line(high))
    assert row["annotations"] == {"model_confidence": 0.99}
    assert not any("confidence" in o for o in row["observables"])
    assert row["observables"][0].startswith("skill=None score=")


def test_observables_are_the_audit_row(library: Library):
    d = decide(Task("t8", "commit this work in git"), library, allowed_tools=TOOLS)
    assert d.observables == [
        f"skill=commit-work score={d.score:.2f} threshold=0.25",
        "tools_missing=[]",
        "wiki_rows=0",
        "docs_supplied=False",
    ]
