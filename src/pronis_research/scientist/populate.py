"""S3.5: populate the library from an accepted plan — the loop `learn` does not do itself.

Everything that reads primary docs, drafts a skill, validates and vets it, and
writes it under the library's ``staged/`` already exists: ``learn.learn`` is
the whole R3 pass, one item at a time. This module is the driver over an
accepted plan (S3's ``plan.PlanItem`` list) that a single call to ``learn``
cannot be: it resolves each item's own primary docs, shares one rate limiter
across the run, keeps going past an item that fails, and reports what
happened. It does not draft, vet, stage or approve anything itself — that
would be a second path around the one gate ``learn.stage`` and
``skills.Library.approve`` already own.

Only ``plan.SKILL_KIND`` items go through this: everything else is, in
``plan.py``'s own words, "an install line the owner runs by hand", and this
module never touches it.

A skill-shaped item's primary docs are read back from its own evidence: S1
and S3 already stamp a web-sourced candidate's evidence with
``source=<url> (EXTERNAL)`` (``plan._source_evidence``) — the vendor's own
documentation that produced the recommendation — so that is where this looks,
rather than asking the plan to carry a second, parallel docs field.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from pronis_research.fetch import DEFAULT_MIN_INTERVAL
from pronis_research.learn import StagedSkill, learn
from pronis_research.polite import RateLimiter
from pronis_research.skills import Library, LibraryError
from pronis_research.synth import ChatFn, SynthError, proxy_chat

from .plan import SKILL_KIND, PlanItem

# A plan is read item by item in one sitting (`plan.DEFAULT_LIMIT` = 8); a run
# populating it stays under that so an accepted plan larger than one sitting
# cannot spend unbounded local-model tokens in one invocation.
DEFAULT_CAP = 5

_SOURCE_URL = re.compile(r"^source=(\S+) \(")


def resolve_docs(item: PlanItem) -> list[str]:
    """The item's own primary docs — the source URLs already in its evidence."""
    return [m.group(1) for line in item.evidence if (m := _SOURCE_URL.match(line))]


@dataclass
class PopulateReport:
    staged: list[StagedSkill] = field(default_factory=list)
    # Names, not errors: the skill was already there, nothing went wrong.
    already_present: list[str] = field(default_factory=list)
    # Each entry: name, the docs that were tried, and why it did not stage.
    failed: list[dict[str, object]] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            "staged": [s.name for s in self.staged],
            "already_present": list(self.already_present),
            "failed": list(self.failed),
        }


def populate(
    items: Sequence[PlanItem],
    library: Library,
    *,
    chat: ChatFn = proxy_chat,
    limiter: RateLimiter | None = None,
    cap: int = DEFAULT_CAP,
) -> PopulateReport:
    """Run ``learn`` over the plan's skill-shaped items, one rate limiter shared.

    Stops enqueuing after ``cap`` skill-shaped items; a doc set that cannot be
    read or a name that already exists is recorded and the run continues.
    """
    report = PopulateReport()
    shared_limiter = limiter if limiter is not None else RateLimiter(DEFAULT_MIN_INTERVAL)
    skill_items = [item for item in items if item.kind == SKILL_KIND][:cap]
    for item in skill_items:
        docs = resolve_docs(item)
        try:
            staged = learn(item.name, docs, library, chat=chat, limiter=shared_limiter)
        except LibraryError as exc:
            if "already exists" in str(exc):
                report.already_present.append(item.name)
            else:
                report.failed.append({"name": item.name, "docs": docs, "reason": str(exc)})
        except SynthError as exc:
            report.failed.append({"name": item.name, "docs": docs, "reason": str(exc)})
        else:
            report.staged.append(staged)
    return report


def render_markdown(report: PopulateReport) -> str:
    lines = ["# Populate run", ""]
    lines.append(f"Staged: {', '.join(s.name for s in report.staged) or 'none'}")
    lines.append(f"Already present: {', '.join(report.already_present) or 'none'}")
    lines.append("")
    if report.failed:
        lines.append("## Failed")
        for entry in report.failed:
            lines.append(f"- {entry['name']}: {entry['reason']} (docs: {entry['docs']})")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json
    from pathlib import Path

    from .plan import Ledger

    parser = argparse.ArgumentParser(prog="hai-populate")
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--cap", type=int, default=DEFAULT_CAP)
    parser.add_argument("--md-out", default="var/populate.md", type=Path)
    args = parser.parse_args(argv)

    plan_record = json.loads(args.plan.read_text(encoding="utf-8"))
    accepted = Ledger.load(args.ledger).accepted
    items = [
        PlanItem(**{**raw, "evidence": tuple(raw["evidence"])})
        for raw in plan_record.get("items") or ()
        if raw.get("id") in accepted
    ]
    library = Library.load(args.library)
    report = populate(items, library, cap=args.cap)
    args.md_out.parent.mkdir(parents=True, exist_ok=True)
    args.md_out.write_text(render_markdown(report), encoding="utf-8")
    print(
        f"staged={len(report.staged)} already_present={len(report.already_present)} "
        f"failed={len(report.failed)} — {args.md_out}"
    )
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
