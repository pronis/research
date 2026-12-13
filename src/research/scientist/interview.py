"""S2: a fixed, human-present interview that turns a stated ask into an intent brief.

Five Whys-shaped question set: why do you want this behaviour, what should it
explicitly NOT do, when have you seen an AI get this wrong before (the Minimal
Instruction Layer research, §7, names Five Whys and structured interviewing as
requirements engineering's literature for drawing out actual intent instead of
a first phrasing). Two vetted flows already do a version of this and this
module borrows their question *shape*, not their machinery: `seed/skills/grilling`
for asking one question at a time and waiting on each answer rather than
front-loading a checklist, and `seed/skills/requirements-clarity` for the
"what's explicitly NOT included" category — neither skill's scoring rubric or
PRD template is used here.

This does not start from a blank human. Each question is PRIMED: its
situational clause is filled from the S0 inventory (`inventory.scan`'s record)
and the S1 ranked gaps (`gaps.find_gaps`'s output) handed in, so "why do you
want this" names skills, repos or gaps that actually exist on this machine
rather than asking in the abstract. An inventory/gaps pair that differs
changes the rendered question text — that is the whole point of priming, and
`tests/test_interview.py` proves it rather than asserting it.

Foreground only, never a background job: `pronis/background/trust.py` caps
`max_proactive_items` at 1 for every trust dial as a hard invariant, and an
interview is a multi-turn, human-present exchange that invariant has no room
to express — it must never be spread across ticks, so this module takes its
answers through a synchronous input callable and is not registered anywhere
a background scheduler could reach it.

The question set is STATIC in v1 — the research's own recommendation ("a
static Q&A flow is the lazy-correct version, upgrade only if it measurably
under-elicits"). `QUESTIONS` is a plain tuple of `Question` objects precisely
so a later adaptive follow-up generator could extend or replace entries
without restructuring `run_interview`; none is built here.

The output is a written intent brief: every raw answer preserved verbatim
next to a mechanical distillation keyed by question id (no LLM compression —
that is Stage B of the same research note, and a separate, later pass over
this brief's output, not built here).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# What a question's raw response becomes when the interviewee gave nothing —
# never silently dropped, always a named status on the answer.
STATUS_ANSWERED = "answered"
STATUS_SKIPPED = "skipped"

InputFn = Callable[[str], str]
PrimeFn = Callable[["PrimingContext"], str]


@dataclass(frozen=True)
class PrimingContext:
    """The situational facts a question may quote — read off S0's inventory
    record and S1's ranked gaps, never invented."""

    inventory: dict[str, Any] = field(default_factory=dict)
    gaps: tuple[dict[str, Any], ...] = ()

    @property
    def skill_names(self) -> tuple[str, ...]:
        return tuple(
            str(e["name"])
            for e in self.inventory.get("entries", [])
            if e.get("kind") == "skill"
        )

    @property
    def repo_languages(self) -> tuple[str, ...]:
        seen: list[str] = []
        for entry in self.inventory.get("entries", []):
            if entry.get("kind") != "git_repo":
                continue
            lang = (entry.get("detail") or {}).get("primary_language")
            if lang and lang not in seen:
                seen.append(str(lang))
        return tuple(seen)

    @property
    def top_gap_names(self) -> tuple[str, ...]:
        return tuple(str(g.get("name") or g.get("id", "")) for g in self.gaps[:3])


def _no_prime(_ctx: PrimingContext) -> str:
    return ""


def _prime_existing_skills(ctx: PrimingContext) -> str:
    names = ctx.skill_names
    if not names:
        return ""
    return f" (you already have {', '.join(names[:3])} — reuse one of those, or stand apart)"


def _prime_top_gap(ctx: PrimingContext) -> str:
    names = ctx.top_gap_names
    if not names:
        return ""
    return f" (your setup is currently missing {names[0]} — is that part of what's wrong here)"


def _prime_repo_languages(ctx: PrimingContext) -> str:
    langs = ctx.repo_languages
    if not langs:
        return ""
    return f" — your repos lean {', '.join(langs[:3])}, does that constrain it"


@dataclass(frozen=True)
class Question:
    id: str
    template: str  # always contains the literal "{primed}" slot, empty prime included
    prime: PrimeFn = _no_prime

    def render(self, ctx: PrimingContext) -> str:
        return self.template.format(primed=self.prime(ctx))


# Static in v1. A tuple of data, not a hardcoded function body, so a later
# adaptive generator has somewhere to append or override without touching
# run_interview.
QUESTIONS: tuple[Question, ...] = (
    Question("what", "What do you want this behaviour to do, in your own words?"),
    Question("why_1", "Why do you want it to do that{primed}?", _prime_existing_skills),
    Question("why_2", "Why does that matter — what happens if it never gets built?"),
    Question("not_do", "What should it explicitly NOT do?"),
    Question(
        "seen_wrong",
        "When have you seen an AI get this wrong before{primed}?",
        _prime_top_gap,
    ),
    Question(
        "fit",
        "Is there anything about your own setup{primed} that this needs to fit?",
        _prime_repo_languages,
    ),
)


@dataclass(frozen=True)
class Answer:
    question_id: str
    question_text: str
    response: str
    status: str  # STATUS_ANSWERED | STATUS_SKIPPED

    def to_dict(self) -> dict[str, Any]:
        return {
            "question_id": self.question_id,
            "question_text": self.question_text,
            "response": self.response,
            "status": self.status,
        }


@dataclass(frozen=True)
class IntentBrief:
    generated_at: str
    answers: tuple[Answer, ...]
    distillation: dict[str, str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "generated_at": self.generated_at,
            "answers": [a.to_dict() for a in self.answers],
            "distillation": self.distillation,
        }


def _distill(answers: Sequence[Answer]) -> dict[str, str]:
    """Structure the raw answers under their question id — quotable, not compressed.

    This is not Stage B (that pass shrinks a transcript into a minimal
    name/description/body triple through an LLM turn); this is Stage A's own
    output, organized so a later pass has named fields to compress from.
    """
    return {a.question_id: (a.response if a.status == STATUS_ANSWERED else "") for a in answers}


def run_interview(
    ask: InputFn,
    *,
    inventory: dict[str, Any] | None = None,
    gaps: Sequence[dict[str, Any]] = (),
    questions: Sequence[Question] = QUESTIONS,
    generated_at: str | None = None,
) -> IntentBrief:
    """Ask every question in order through `ask`, one at a time, and preserve every answer.

    `ask` takes the rendered question text and returns the interviewee's raw
    response; tests pass a scripted lookup instead of `input`, so this never
    needs a terminal. A blank or whitespace-only response is recorded with
    `status=STATUS_SKIPPED` rather than being left out of the brief.
    """
    ctx = PrimingContext(inventory=dict(inventory or {}), gaps=tuple(gaps))
    answers = []
    for question in questions:
        text = question.render(ctx)
        raw = ask(text)
        status = STATUS_SKIPPED if not raw or not raw.strip() else STATUS_ANSWERED
        answers.append(Answer(question.id, text, raw, status))
    frozen_answers = tuple(answers)
    return IntentBrief(
        generated_at=generated_at or datetime.now(UTC).isoformat(),
        answers=frozen_answers,
        distillation=_distill(frozen_answers),
    )


def render_markdown(brief: IntentBrief) -> str:
    lines = ["# Intent brief", "", f"Generated: {brief.generated_at}", ""]
    for answer in brief.answers:
        lines.append(f"## {answer.question_text}")
        lines.append("")
        if answer.status == STATUS_SKIPPED:
            lines.append("_(skipped)_")
        else:
            lines.append(f"> {answer.response}")
        lines.append("")
    return "\n".join(lines)


def write_record(brief: IntentBrief, json_path: Path, md_path: Path) -> None:
    json_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(brief.to_dict(), indent=2, sort_keys=True) + "\n"
    json_path.write_text(payload, encoding="utf-8")
    md_path.write_text(render_markdown(brief), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="pronis-interview")
    parser.add_argument("--inventory", type=Path, default=None)
    parser.add_argument("--gaps", type=Path, default=None)
    parser.add_argument("--json-out", default="var/intent.json", type=Path)
    parser.add_argument("--md-out", default="var/intent.md", type=Path)
    args = parser.parse_args(argv)

    inventory = json.loads(args.inventory.read_text(encoding="utf-8")) if args.inventory else None
    gaps = json.loads(args.gaps.read_text(encoding="utf-8")) if args.gaps else []

    brief = run_interview(input, inventory=inventory, gaps=gaps)
    write_record(brief, args.json_out, args.md_out)
    print(f"wrote intent brief to {args.json_out} and {args.md_out}")
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
