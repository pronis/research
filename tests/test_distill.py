"""Stage B: distillation over a mocked model seam, then routed through dispatch."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from openjarvis.intelligence.model_catalog import register_builtin_models

from hai_research.dispatch import assemble
from hai_research.scientist import interview as iv
from hai_research.scientist.distill import (
    DistillError,
    Triple,
    build_prompt,
    distill,
    parse_triple,
    render_for_task,
)
from hai_research.skills import Library
from hai_research.verdict import Task, decide
from tests.test_skills import seeded  # noqa: F401

TOOLS = frozenset({"git_tool", "file_read"})

GOOD_REPLY = json.dumps(
    {
        "name": "guard-not-do",
        "description": "Before touching git history, confirm the owner did not rule it out.",
        "body": "Check the interview's not_do answer before any force-push or rebase.",
    }
)


@pytest.fixture
def library(seeded: Path) -> Library:  # noqa: F811
    return Library.load(seeded)


def scripted_brief() -> iv.IntentBrief:
    responses = [
        "never force-push over someone else's commits",
        "because a bad rewrite already ate a day of the owner's work",
        "because trust in the tool disappears the day it happens again",
        "must not rewrite history on a branch it did not create",
        "an agent force-pushed over a peer's unpushed commits",
        "must fit the existing dispatch pinning shape",
    ]
    order = list(responses)

    def ask(_question_text: str) -> str:
        return order.pop(0)

    return iv.run_interview(ask, generated_at="2026-09-06T00:00:00+00:00")


def test_parse_triple_reads_the_models_json():
    triple = parse_triple(GOOD_REPLY)
    assert triple == Triple(
        name="guard-not-do",
        description="Before touching git history, confirm the owner did not rule it out.",
        body="Check the interview's not_do answer before any force-push or rebase.",
    )


def test_parse_triple_rejects_a_label_with_no_unpack():
    bare = json.dumps({"name": "guard-not-do", "description": "Guard Not Do", "body": "x"})
    with pytest.raises(DistillError, match="restates the name"):
        parse_triple(bare)


def test_parse_triple_rejects_a_missing_description():
    no_desc = json.dumps({"name": "guard-not-do", "description": "", "body": "x"})
    with pytest.raises(DistillError, match="no description"):
        parse_triple(no_desc)


def test_parse_triple_rejects_unparseable_reply():
    with pytest.raises(DistillError, match="not JSON"):
        parse_triple("not json at all")


def test_build_prompt_carries_every_answer_and_marks_skipped():
    def ask(question_text: str) -> str:
        return "" if question_text == iv.QUESTIONS[0].template else "answered"

    brief = iv.run_interview(ask)
    prompt = build_prompt(brief)
    assert prompt[0]["role"] == "system"
    user = prompt[1]["content"]
    assert "(skipped)" in user
    assert "answered" in user


def test_distill_refuses_a_brief_with_nothing_answered():
    brief = iv.run_interview(lambda _q: "   ")
    with pytest.raises(DistillError, match="no answered question"):
        distill(brief)


def test_distill_calls_the_mocked_seam_and_returns_the_triple():
    brief = scripted_brief()
    seen: list[list[dict[str, str]]] = []

    def fake_chat(messages: list[dict[str, str]]) -> str:
        seen.append(messages)
        return GOOD_REPLY

    triple = distill(brief, chat=fake_chat)

    assert triple.name == "guard-not-do"
    assert seen and "never force-push" in seen[0][1]["content"]


def test_distilled_triple_lands_as_a_pinned_task_message(library: Library):
    """The whole write-back seam: interview -> Stage B -> dispatch.assemble.

    No network: `chat` is a plain scripted callable, never `synth.proxy_chat`.
    """
    register_builtin_models()
    brief = scripted_brief()
    triple = distill(brief, chat=lambda _messages: GOOD_REPLY)

    decision = decide(Task("t1", "commit this work in git"), library, allowed_tools=TOOLS)
    launch = assemble(decision, library, owner_intent=render_for_task(triple))

    identity, task = launch.messages
    assert task["role"] == "user" and task["name"] == "task"
    assert "# Owner intent" in task["content"]
    assert triple.name in task["content"]
    assert triple.description in task["content"]
    assert triple.body in task["content"]
