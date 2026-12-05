"""S3: the intent brief and the ranked gaps become an adoption plan, accepted item by item.

S1 says what is missing and how it ranked; S2 says what the owner actually
wants and what he explicitly does not. This module joins them into a written
plan: one item per thing worth adopting, each carrying its name, what it does
in one line, why it fits *this* user with the inventory or repo evidence that
produced it quoted back, a reversible add step with its undo, a provenance
label, and a confidence annotation no branch reads.

THE HARD RULE, and the security seam of the whole scientist lane: **the plan is
data.** Nothing here installs anything. No code path in this module shells out
— no ``subprocess``, no ``os.system``, no package manager, no shell at all —
and ``tests/test_plan.py`` asserts that against the module's own source rather
than trusting this paragraph. A recommendation engine that reads the open
internet and can also execute is the one shape this must never take: the
install string is text the owner reads and runs himself.

Acceptance is a separate, explicit act (``accept``), never a side effect of
building the plan. Anything skill-shaped goes through the gate that already
exists — ``learn.stage`` writes under the library's ``staged/`` and
``skills.Library.approve`` is the owner's later, second move. This module never
calls ``approve`` and never opens a second staging path.

Provenance is carried, not re-decided: ``fetch.py`` stamps every fetched page
``taint.TAINT``, so a candidate that arrives with that stamp (on itself or on
any of its sources) is ``external_untrusted`` here and can never be marked
auto-accepted. Anything derived from the owner's own answers or his own
exported catalog is ``owner_decision``.

Every decision is written to a ledger keyed by item id: an acceptance records
what was accepted and where it was staged, with ``used="unknown"`` in the shape
S0's inventory uses, so S5 can ask later whether the thing was ever used; a
rejection is what keeps the next run from proposing it again.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pronis_research.learn import stage as stage_skill_package
from pronis_research.skills import Library
from pronis_research.taint import TAINT

# Where an item came from. Owner-derived is anything read off his own machine,
# his own exported catalog, or his own interview answers; external is anything
# that came off the open web, and the label is copied from the taint stamp
# rather than judged again here.
PROVENANCE_OWNER = "owner_decision"
PROVENANCE_EXTERNAL = "external_untrusted"
PROVENANCES = frozenset({PROVENANCE_OWNER, PROVENANCE_EXTERNAL})

DECISION_ACCEPTED = "accepted"
DECISION_REJECTED = "rejected"

# The one kind that has a staging gate of its own; everything else is an
# install line the owner runs by hand.
SKILL_KIND = "skill"

# The plan is read item by item in one sitting — longer than this is a backlog,
# not a decision the owner can actually make.
DEFAULT_LIMIT = 8

# Score bands for the confidence annotation. Written down, shown, branched on
# never — the same rule gaps.py applies to a model's opinion.
_CONFIDENCE_BANDS = ((12.0, "high"), (7.0, "medium"))
_QUOTE_CHARS = 160


class PlanError(Exception):
    """The plan cannot be built as data: no evidence, no undo, or a label misapplied."""


@dataclass(frozen=True)
class PlanItem:
    id: str
    kind: str
    name: str
    # One line, what it does. Not a pitch.
    does: str
    # Why it fits this person, with the evidence that produced it quoted in.
    why_this_user: str
    # The observables the ranking actually saw — the audit row, carried from S1.
    evidence: tuple[str, ...]
    install: str
    undo: str
    provenance: str
    # The model's number and anything else advisory. No branch reads these.
    annotations: dict[str, Any] = field(default_factory=dict)
    # No path in v1 sets this True. It exists so that when one is added it
    # cannot silently include web-sourced items: the invariant is enforced at
    # construction, below, not left to the caller that adds the path.
    auto_accept: bool = False

    def __post_init__(self) -> None:
        if self.provenance not in PROVENANCES:
            raise PlanError(f"{self.id}: unknown provenance {self.provenance!r}")
        if not self.evidence:
            raise PlanError(f"{self.id}: no evidence — a plan item is never a generic pitch")
        if not self.install or not self.undo:
            raise PlanError(f"{self.id}: no reversible add step (need both install and undo)")
        if self.auto_accept and self.provenance == PROVENANCE_EXTERNAL:
            raise PlanError(f"{self.id}: {PROVENANCE_EXTERNAL} can never be auto-accepted")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "name": self.name,
            "does": self.does,
            "why_this_user": self.why_this_user,
            "evidence": list(self.evidence),
            "install": self.install,
            "undo": self.undo,
            "provenance": self.provenance,
            "annotations": self.annotations,
            "auto_accept": self.auto_accept,
        }


@dataclass(frozen=True)
class Plan:
    generated_at: str
    items: tuple[PlanItem, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "generated_at": self.generated_at,
            "items": [item.to_dict() for item in self.items],
        }


# --- building the plan (data only) ---------------------------------------------


def _as_dict(candidate: Any) -> dict[str, Any]:
    return candidate.to_dict() if hasattr(candidate, "to_dict") else dict(candidate)


def _tainted(raw: dict[str, Any]) -> bool:
    """The stamp `fetch.py` put on the material, read back — never re-judged."""
    if str(raw.get("taint", "")) == TAINT:
        return True
    if str(raw.get("provenance", "")) == PROVENANCE_EXTERNAL:
        return True
    for source in raw.get("sources") or ():
        stamp = source.get("taint") if isinstance(source, dict) else getattr(source, "taint", "")
        if str(stamp) == TAINT:
            return True
    return False


def _source_evidence(raw: dict[str, Any]) -> list[str]:
    lines = []
    for source in raw.get("sources") or ():
        url = source.get("url") if isinstance(source, dict) else getattr(source, "url", "")
        if url:
            lines.append(f"source={url} ({TAINT})")
    return lines


def _confidence(score: float | None) -> str:
    if score is None:
        return "unranked"
    for floor, label in _CONFIDENCE_BANDS:
        if score >= floor:
            return label
    return "low"


def _distillation(brief: Any) -> dict[str, str]:
    if brief is None:
        return {}
    raw = brief.to_dict() if hasattr(brief, "to_dict") else dict(brief)
    return {str(k): str(v) for k, v in (raw.get("distillation") or {}).items()}


def _quoted_intent(name: str, distillation: dict[str, str]) -> str:
    """The owner's own words, when he named this thing — mechanical, no inference."""
    needle = name.lower()
    for answer in distillation.values():
        if needle and needle in answer.lower():
            return answer.strip()[:_QUOTE_CHARS]
    return ""


def _ruled_out(name: str, distillation: dict[str, str]) -> bool:
    """He already said not this, in the question that asks exactly that."""
    return bool(name) and name.lower() in distillation.get("not_do", "").lower()


def _why_this_user(raw: dict[str, Any], evidence: Sequence[str], quote: str) -> str:
    parts = [str(raw.get("why") or raw.get("description") or "").strip()]
    parts.append("On this machine: " + "; ".join(evidence) + ".")
    if quote:
        parts.append(f'You said: "{quote}"')
    return " ".join(p for p in parts if p)


def _item(raw: dict[str, Any], distillation: dict[str, str]) -> PlanItem:
    kind = str(raw.get("kind", ""))
    name = str(raw.get("name", ""))
    item_id = str(raw.get("id") or f"{kind}:{name}")
    evidence = tuple(str(o) for o in (raw.get("observables") or ())) + tuple(_source_evidence(raw))
    annotations = dict(raw.get("annotations") or {})
    annotations["confidence"] = _confidence(raw.get("score"))
    return PlanItem(
        id=item_id,
        kind=kind,
        name=name,
        does=str(raw.get("does") or raw.get("description") or "").strip()
        or f"adds {name} ({kind}) to this setup",
        why_this_user=_why_this_user(raw, evidence, _quoted_intent(name, distillation)),
        evidence=evidence,
        install=str(raw.get("install", "")),
        undo=str(raw.get("undo", "")),
        provenance=PROVENANCE_EXTERNAL if _tainted(raw) else PROVENANCE_OWNER,
        annotations=annotations,
    )


def build_plan(
    brief: Any,
    gaps: Iterable[Any],
    *,
    external: Iterable[Any] = (),
    ledger: Ledger | None = None,
    limit: int | None = DEFAULT_LIMIT,
    generated_at: str | None = None,
) -> Plan:
    """Join S2's brief with S1's ranked gaps into items the owner decides on.

    Order is S1's ranking, untouched; web-sourced candidates follow the
    owner-derived ones. Nothing is installed, staged, or executed here — the
    return value is data.
    """
    distillation = _distillation(brief)
    already_rejected = ledger.rejected if ledger is not None else frozenset()
    items: list[PlanItem] = []
    for candidate in (*gaps, *external):
        raw = _as_dict(candidate)
        item = _item(raw, distillation)
        if item.id in already_rejected or _ruled_out(item.name, distillation):
            continue
        items.append(item)
    if limit is not None:
        items = items[:limit]
    return Plan(
        generated_at=generated_at or datetime.now(UTC).isoformat(),
        items=tuple(items),
    )


# --- the ledger: what the owner decided, and whether it was ever used ----------


@dataclass
class Ledger:
    """Every decision, keyed by item id. Append-in-place: a later decision wins."""

    path: Path | None = None
    decisions: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def load(cls, path: str | Path) -> Ledger:
        path = Path(path)
        if not path.is_file():
            return cls(path=path)
        record = json.loads(path.read_text(encoding="utf-8"))
        decisions = {str(d["item_id"]): dict(d) for d in record.get("decisions") or ()}
        return cls(path=path, decisions=decisions)

    def _ids(self, decision: str) -> frozenset[str]:
        return frozenset(k for k, d in self.decisions.items() if d.get("decision") == decision)

    @property
    def rejected(self) -> frozenset[str]:
        return self._ids(DECISION_REJECTED)

    @property
    def accepted(self) -> frozenset[str]:
        return self._ids(DECISION_ACCEPTED)

    def record(
        self,
        item: PlanItem,
        decision: str,
        *,
        note: str = "",
        staged_path: str | None = None,
        at: str | None = None,
    ) -> dict[str, Any]:
        entry = {
            "item_id": item.id,
            "kind": item.kind,
            "name": item.name,
            "decision": decision,
            "provenance": item.provenance,
            "install": item.install,
            "undo": item.undo,
            "note": note,
            "staged_path": staged_path,
            "decided_at": at or datetime.now(UTC).isoformat(),
            # S0's own field name: S5 fills it in once it can measure use.
            "used": "unknown",
        }
        self.decisions[item.id] = entry
        if self.path is not None:
            self.save()
        return entry

    def save(self, path: str | Path | None = None) -> Path:
        target = Path(path) if path is not None else self.path
        if target is None:
            raise PlanError("ledger has no path to save to")
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {"decisions": [self.decisions[k] for k in sorted(self.decisions)]}
        target.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return target


def skill_draft(item: PlanItem) -> dict[str, Any]:
    """The item as ``learn.stage``'s input — no scripts, so nothing runnable is staged."""
    body = (
        f"{item.why_this_user}\n\n"
        f"Add: {item.install}\n\n"
        f"Undo: {item.undo}\n"
    )
    return {"name": item.name, "description": item.does, "body": body, "evals": []}


def accept(
    item: PlanItem,
    ledger: Ledger,
    *,
    library: Library | None = None,
    sources: Sequence[Any] = (),
    note: str = "",
    at: str | None = None,
) -> dict[str, Any]:
    """The owner's explicit act — stages a skill, activates nothing, installs nothing.

    A skill-shaped item goes through ``learn.stage``, the one staging path, and
    stops there: making it routable is ``Library.approve``, the owner's second,
    separate move, which this module never calls. Any other kind is recorded
    only; its install line stays text for him to run.
    """
    staged_path = None
    if item.kind == SKILL_KIND and library is not None:
        staged = stage_skill_package(library, skill_draft(item), list(sources))
        staged_path = str(staged.path)
    return ledger.record(item, DECISION_ACCEPTED, note=note, staged_path=staged_path, at=at)


def reject(
    item: PlanItem, ledger: Ledger, *, note: str = "", at: str | None = None
) -> dict[str, Any]:
    """Recorded so the next run does not propose it again."""
    return ledger.record(item, DECISION_REJECTED, note=note, at=at)


def render_markdown(plan: Plan) -> str:
    lines = ["# Adoption plan", "", f"Generated: {plan.generated_at}", ""]
    if not plan.items:
        lines += ["Nothing to propose.", ""]
    for n, item in enumerate(plan.items, 1):
        lines.append(f"## {n}. {item.name} ({item.kind})")
        lines += ["", item.does, "", item.why_this_user, ""]
        lines.append("Evidence: " + "; ".join(item.evidence))
        lines.append("")
        lines.append(f"Add: `{item.install}`")
        lines.append(f"Undo: `{item.undo}`")
        lines.append(f"Provenance: {item.provenance}")
        lines.append(f"Annotations (not branched on): {json.dumps(item.annotations)}")
        lines += ["", "Accept / reject: your call, one at a time.", ""]
    return "\n".join(lines)


def write_record(plan: Plan, json_path: Path, md_path: Path) -> None:
    json_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(
        json.dumps(plan.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    md_path.write_text(render_markdown(plan), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    """Write the plan out for the owner to read. Never installs, never accepts."""
    import argparse

    parser = argparse.ArgumentParser(prog="hai-plan")
    parser.add_argument("--intent", type=Path, default=None)
    parser.add_argument("--gaps", type=Path, default=None)
    parser.add_argument("--ledger", type=Path, default=Path("var/plan-ledger.json"))
    parser.add_argument("--json-out", default="var/plan.json", type=Path)
    parser.add_argument("--md-out", default="var/plan.md", type=Path)
    parser.add_argument("--limit", default=DEFAULT_LIMIT, type=int)
    args = parser.parse_args(argv)

    brief = json.loads(args.intent.read_text(encoding="utf-8")) if args.intent else None
    gaps = json.loads(args.gaps.read_text(encoding="utf-8")) if args.gaps else []
    ledger = Ledger.load(args.ledger)
    plan = build_plan(brief, gaps, ledger=ledger, limit=args.limit)
    write_record(plan, args.json_out, args.md_out)
    print(f"{len(plan.items)} items to decide on — {args.md_out}")
    for item in plan.items:
        print(f"  {item.provenance:19} {item.id}")
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
