"""The verdict branches on observables only; the in-run trigger re-opens it by count."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hai_research.skills import Library
from hai_research.verdict import (
    Decision,
    RunMonitor,
    Task,
    Verdict,
    audit_line,
    decide,
    reopen,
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


def test_learn_first_when_no_skill_but_docs_reachable(library: Library):
    task = Task("t2", "configure a caddy reverse proxy", docs=("http://docs.test/caddy",))
    d = decide(task, library, allowed_tools=TOOLS)
    assert d.verdict is Verdict.LEARN_FIRST
    assert d.skill is None
    assert d.docs_reachable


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
        "docs_reachable=False",
    ]


def test_monitor_fires_on_consecutive_failures():
    m = RunMonitor(max_consecutive_failures=2)
    assert m.observe("shell_exec", {"cmd": "a"}, ok=False) is None
    assert m.observe("shell_exec", {"cmd": "b"}, ok=True) is None  # a success resets the run
    assert m.observe("shell_exec", {"cmd": "c"}, ok=False) is None
    t = m.observe("shell_exec", {"cmd": "d"}, ok=False)
    assert t is not None and t.kind == "consecutive_failures"


def test_monitor_fires_on_repeated_identical_call():
    m = RunMonitor()
    assert m.observe("file_read", {"path": "x"}, ok=True) is None
    t = m.observe("file_read", {"path": "x"}, ok=True)
    assert t is not None and t.kind == "repeated_call"
    assert m.observe("file_read", {"path": "y"}, ok=True) is None


def test_monitor_fires_when_the_step_budget_is_exceeded():
    m = RunMonitor(step_budget=2)
    assert m.observe("a", {}, ok=True) is None
    assert m.observe("b", {}, ok=True) is None
    t = m.observe("c", {}, ok=True)
    assert t is not None and t.kind == "step_budget"


def test_reopen_excludes_the_failing_skill_and_records_the_trigger(library: Library):
    task = Task("t9", "commit this work in git", docs=("http://docs.test/git",))
    first = decide(task, library, allowed_tools=TOOLS)
    assert first.verdict is Verdict.CAN
    m = RunMonitor(max_consecutive_failures=1)
    trigger = m.observe("git_tool", {"op": "commit"}, ok=False)
    second: Decision = reopen(first, trigger, library, allowed_tools=TOOLS)
    assert second.verdict is Verdict.LEARN_FIRST
    assert second.skill is None
    assert second.observables[0] == "reopened: consecutive_failures 1 on git_tool"
    # Same trigger, no docs and no wiki row: nowhere left to go but up.
    bare = decide(Task("t10", "commit this work in git"), library, allowed_tools=TOOLS)
    assert reopen(bare, trigger, library, allowed_tools=TOOLS).verdict is Verdict.ESCALATE
