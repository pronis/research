"""S2: the interview is scripted end to end — no terminal, no real inventory."""

from __future__ import annotations

from pronis_research.scientist import interview as iv


def scripted(answers: dict[str, str]) -> iv.InputFn:
    """A fake `ask` keyed by question id, matched via the rendered question text."""
    order = list(answers.values())

    def ask(_question_text: str) -> str:
        return order.pop(0)

    return ask


INVENTORY_WITH_SKILLS_AND_REPOS = {
    "entries": [
        {"kind": "skill", "name": "commit-work", "source": "x", "detail": {}},
        {"kind": "skill", "name": "grilling", "source": "x", "detail": {}},
        {
            "kind": "git_repo",
            "name": "hai-research",
            "source": "x",
            "detail": {"primary_language": "Python"},
        },
    ]
}

GAPS_WITH_A_TOP_ENTRY = [
    {"id": "skill:requirements-clarity", "name": "requirements-clarity", "kind": "skill"},
]


def test_scripted_qa_yields_a_brief_with_every_answer_preserved():
    responses = [
        "a foreground interview module",
        "because the scientist lane needs Stage A",
        "because otherwise the brief starts from a blank slate",
        "must not run as a background job",
        "an agent that skipped the not-do question and broke something",
        "must fit the existing scientist package",
    ]
    ask = scripted({q.id: r for q, r in zip(iv.QUESTIONS, responses, strict=True)})

    brief = iv.run_interview(ask, generated_at="2026-09-06T00:00:00+00:00")

    assert len(brief.answers) == len(iv.QUESTIONS)
    assert [a.response for a in brief.answers] == responses
    assert all(a.status == iv.STATUS_ANSWERED for a in brief.answers)
    # distillation is keyed by question id and quotes the same raw text back
    assert brief.distillation["what"] == responses[0]
    assert brief.distillation["not_do"] == responses[3]


def test_questions_vary_with_the_inventory_and_gaps_handed_in():
    empty_ctx_questions = [q.render(iv.PrimingContext()) for q in iv.QUESTIONS]
    primed_ctx_questions = [
        q.render(
            iv.PrimingContext(
                inventory=INVENTORY_WITH_SKILLS_AND_REPOS,
                gaps=tuple(GAPS_WITH_A_TOP_ENTRY),
            )
        )
        for q in iv.QUESTIONS
    ]

    assert empty_ctx_questions != primed_ctx_questions
    # the primed run actually names things this scan found — not a generic reword
    joined = " ".join(primed_ctx_questions)
    assert "commit-work" in joined
    assert "requirements-clarity" in joined
    assert "Python" in joined
    # an unprimed question with no situational clause renders identically either way
    assert empty_ctx_questions[0] == primed_ctx_questions[0]


def test_run_interview_wires_inventory_and_gaps_into_the_rendered_questions():
    seen_questions: list[str] = []

    def ask(question_text: str) -> str:
        seen_questions.append(question_text)
        return "answer"

    iv.run_interview(
        ask,
        inventory=INVENTORY_WITH_SKILLS_AND_REPOS,
        gaps=GAPS_WITH_A_TOP_ENTRY,
    )

    assert any("commit-work" in q for q in seen_questions)
    assert any("requirements-clarity" in q for q in seen_questions)


def test_empty_or_whitespace_answer_is_recorded_as_skipped_not_dropped():
    def ask(_question_text: str) -> str:
        return "   "

    brief = iv.run_interview(ask)

    assert len(brief.answers) == len(iv.QUESTIONS)
    assert all(a.status == iv.STATUS_SKIPPED for a in brief.answers)
    # the raw (whitespace) response still rides along, never discarded
    assert all(a.response == "   " for a in brief.answers)
    # distillation never surfaces a skipped answer as if it were content
    assert all(v == "" for v in brief.distillation.values())


def test_render_markdown_marks_skipped_answers_and_quotes_the_rest():
    def ask(question_text: str) -> str:
        return "" if question_text == iv.QUESTIONS[0].template else "an answer"

    brief = iv.run_interview(ask, generated_at="2026-09-06T00:00:00+00:00")
    md = iv.render_markdown(brief)

    assert "_(skipped)_" in md
    assert "> an answer" in md


def test_write_record_writes_json_and_markdown(tmp_path):
    brief = iv.run_interview(lambda _q: "ok", generated_at="2026-09-06T00:00:00+00:00")

    json_path = tmp_path / "intent.json"
    md_path = tmp_path / "intent.md"
    iv.write_record(brief, json_path, md_path)

    assert json_path.is_file()
    assert md_path.is_file()
    assert "Intent brief" in md_path.read_text(encoding="utf-8")
