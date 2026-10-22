"""Stage 4's capability verdict — mechanical, never a self-report.

``decide`` branches on observables only: a skill matches (lexical score over
the threshold), the wiki covers the topic (rows in the KB), the tool allow-list
carries what the task and the skill need, and primary docs are supplied for
the task. Reachability itself is a network call, so it belongs to ``learn``'s
fetch attempt, not to this cheap check.
A model's confidence rides along as an annotation and is never read by a
branch (Spec 5: measured self-assessment is the weakest capability in the
stack). Reopening after a failed run is a second ``decide`` with the failed
skill in ``exclude``.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum

from .skills import MATCH_THRESHOLD, Library

CoverageFn = Callable[[str], int]


class Verdict(StrEnum):
    CAN = "can"
    LEARN_FIRST = "learn-first"
    ESCALATE = "escalate"


@dataclass(frozen=True)
class Task:
    id: str
    text: str
    needs_tools: frozenset[str] = frozenset()
    # Primary documentation the learn-first pass would read.
    docs: tuple[str, ...] = ()


@dataclass
class Decision:
    task: Task
    verdict: Verdict
    skill: str | None
    score: float
    covered: int
    tools_missing: frozenset[str]
    docs_supplied: bool
    # What the branch actually saw, in order — the audit row.
    observables: list[str] = field(default_factory=list)
    # Logged, displayed, never branched on.
    annotations: dict[str, object] = field(default_factory=dict)

    def annotate(self, key: str, value: object) -> Decision:
        self.annotations[key] = value
        return self


def decide(
    task: Task,
    library: Library,
    *,
    allowed_tools: frozenset[str],
    coverage: CoverageFn | None = None,
    threshold: float = MATCH_THRESHOLD,
    exclude: frozenset[str] = frozenset(),
    observables: list[str] | None = None,
) -> Decision:
    seen = list(observables or [])
    matches = library.match(task.text, exclude=exclude)
    best = matches[0] if matches and matches[0].score >= threshold else None
    seen.append(
        f"skill={best.name if best else None} score={matches[0].score if matches else 0.0:.2f}"
        f" threshold={threshold}"
    )
    needed = set(task.needs_tools)
    if best is not None:
        needed |= set(library.active[best.name].required_capabilities)
    missing = frozenset(needed - allowed_tools)
    seen.append(f"tools_missing={sorted(missing)}")
    covered = coverage(task.text) if coverage is not None else 0
    seen.append(f"wiki_rows={covered}")
    supplied = bool(task.docs)
    seen.append(f"docs_supplied={supplied}")

    if missing:
        verdict = Verdict.ESCALATE  # no skill or page fixes an allow-list
    elif best is not None:
        verdict = Verdict.CAN
    elif supplied or covered > 0:
        verdict = Verdict.LEARN_FIRST
    else:
        verdict = Verdict.ESCALATE
    return Decision(
        task=task,
        verdict=verdict,
        skill=best.name if best else None,
        score=best.score if best else (matches[0].score if matches else 0.0),
        covered=covered,
        tools_missing=missing,
        docs_supplied=supplied,
        observables=seen,
    )


def audit_line(decision: Decision) -> str:
    """One JSON line per verdict: the observables, then the annotations, marked as such."""
    return json.dumps(
        {
            "task": decision.task.id,
            "verdict": decision.verdict.value,
            "skill": decision.skill,
            "observables": decision.observables,
            "annotations": decision.annotations,
        },
        sort_keys=True,
    )
