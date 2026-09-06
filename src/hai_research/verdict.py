"""Stage 4's capability verdict — mechanical, never a self-report.

``decide`` branches on observables only: a skill matches (lexical score over
the threshold), the wiki covers the topic (rows in the KB), the tool allow-list
carries what the task and the skill need, and primary docs are supplied for
the task. Reachability itself is a network call, so it belongs to ``learn``'s
fetch attempt, not to this cheap check.
A model's confidence rides along as an annotation and is never read by a
branch (Spec 5: measured self-assessment is the weakest capability in the
stack). The same rule holds mid-run: ``RunMonitor`` re-opens the verdict on
N consecutive tool failures, a repeated identical call, or a step budget
exceeded — counted, not judged.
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


# --- in-run: counted triggers re-open the verdict ------------------------------


@dataclass(frozen=True)
class Trigger:
    kind: str
    detail: str


@dataclass
class RunMonitor:
    max_consecutive_failures: int = 3
    step_budget: int = 25
    _failures: int = 0
    _steps: int = 0
    _last_call: tuple[str, str] | None = None

    def observe(self, tool: str, arguments: dict, *, ok: bool) -> Trigger | None:
        """Called once per tool call. Returns the trigger that fired, if any."""
        self._steps += 1
        call = (tool, json.dumps(arguments, sort_keys=True))
        repeated = call == self._last_call
        self._last_call = call
        self._failures = 0 if ok else self._failures + 1
        if self._steps > self.step_budget:
            return Trigger("step_budget", f"{self._steps} > {self.step_budget}")
        if self._failures >= self.max_consecutive_failures:
            return Trigger("consecutive_failures", f"{self._failures} on {tool}")
        if repeated:
            return Trigger("repeated_call", f"{tool} {call[1]}")
        return None


def reopen(
    decision: Decision,
    trigger: Trigger,
    library: Library,
    *,
    allowed_tools: frozenset[str],
    coverage: CoverageFn | None = None,
) -> Decision:
    """The running skill is now known not to carry the task: decide again without it."""
    exclude = frozenset({decision.skill} if decision.skill else ())
    return decide(
        decision.task,
        library,
        allowed_tools=allowed_tools,
        coverage=coverage,
        exclude=exclude,
        observables=[f"reopened: {trigger.kind} {trigger.detail}"],
    )
