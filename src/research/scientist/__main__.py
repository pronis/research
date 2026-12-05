"""The scientist session: one command that runs S0-S5 as an arc, with a person present.

S0-S5 are six importable modules and a person cannot sit in front of an import.
This is the driver over them — scan, gaps, interview, plan with a decision per
item, populate the accepted skill-shaped ones, report — and nothing else. Every
phase's work still happens in the module that owns it; the value added here is
the order, the state between phases, and the human at the prompt.

Three properties the arc needs and a module cannot provide on its own:

*Resumable.* A human-present session gets interrupted — the phone rings after
the interview and the person comes back tomorrow. Each finished phase is
recorded in ``session.json`` and each decision lands in S3's ledger the moment
it is made, so a re-run picks up at the first unfinished phase and, inside the
plan, at the first undecided item. Nothing is ever re-asked.

*Skippable.* ``--scan-only`` runs S0 and S1 and stops: what the machine has and
what it is missing, no questions, nothing written outside two files. That is the
periodic checkup, which is the common case, so it is one flag rather than a
buried mode. ``--skip <phase>`` drops any other phase.

*Bounded.* Each phase declares the paths it may write in ``DECLARED_WRITES``,
and the driver checks the declaration against what actually changed on disk
before marking the phase done — a phase that writes anywhere else raises rather
than being caught later by a test. Installing is not among the writes: the only
thing this command can put on disk is a *staged* skill, which stays inert until
``--approve`` moves it, and every other accepted item comes out of the report as
a line for the owner to run by hand.

Interaction is plain stdin/stdout through an injected ``Console``, so the whole
arc is drivable by a scripted callable and testable with no terminal.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pronis_research.skills import STAGED_DIR, Library, LibraryError
from pronis_research.synth import ChatFn, proxy_chat

from . import gaps, interview, inventory, plan, populate

PHASES = ("scan", "gaps", "interview", "plan", "populate", "report")

# The periodic checkup: what is here, what is missing. No questions, no writes
# beyond the four files those two phases declare.
CHECKUP_PHASES = ("scan", "gaps")

SESSION_FILE = "session.json"

# What each phase may write, relative to the workdir. The driver enforces this
# against the filesystem; it is a contract, not a comment. `populate` also
# writes into the library's `staged/` tree, which is not under the workdir and
# is allowed explicitly in `_allowed`.
DECLARED_WRITES: dict[str, tuple[str, ...]] = {
    "scan": ("inventory.json", "inventory.md"),
    "gaps": ("gaps.json", "gaps.md"),
    "interview": ("intent.json", "intent.md"),
    "plan": ("plan.json", "plan.md", "plan-ledger.json"),
    # The ledger too: populate is where an accepted skill gets its staged_path,
    # the field S5 later reads to ask whether it was ever used.
    "populate": ("populate.md", "plan-ledger.json"),
    "report": ("report.md",),
}

BANNER = (
    "Nothing is installed, activated or changed on this machine without an explicit\n"
    "accept from you, item by item. Accepting a skill drafts it into the library's\n"
    "staged/ directory, where it is inert until you approve it; accepting anything\n"
    "else records the install line for you to run yourself. You can stop at any\n"
    "prompt with Ctrl-C — the run resumes where it left off."
)

ACCEPT, REJECT, SKIP = "accept", "reject", "skip"
_CHOICES = {"a": ACCEPT, "accept": ACCEPT, "r": REJECT, "reject": REJECT}


class ScientistError(Exception):
    """The session cannot go on, or a phase wrote where it said it would not."""


# --- the terminal, as one injectable seam --------------------------------------


@dataclass
class Console:
    """stdin/stdout by default; a scripted pair in tests. No TUI, no dependency."""

    ask: Callable[[str], str] = input
    say: Callable[[str], None] = print


# --- what survives an interruption ---------------------------------------------


@dataclass
class Session:
    """Which phases are finished. Per-item decisions live in S3's ledger, not here."""

    path: Path
    phases: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def load(cls, path: str | Path) -> Session:
        path = Path(path)
        if not path.is_file():
            return cls(path=path)
        record = json.loads(path.read_text(encoding="utf-8"))
        return cls(path=path, phases=dict(record.get("phases") or {}))

    def done(self, name: str) -> bool:
        return bool(self.phases.get(name, {}).get("done"))

    def mark(self, name: str, summary: str) -> None:
        self.phases[name] = {
            "done": True,
            "summary": summary,
            "finished_at": datetime.now(UTC).isoformat(),
        }
        self.save()

    def save(self) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"phases": self.phases}
        self.path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", "utf-8")
        return self.path


def _snapshot(roots: Sequence[Path]) -> dict[Path, tuple[int, int]]:
    seen: dict[Path, tuple[int, int]] = {}
    for root in roots:
        if root.is_dir():
            for child in root.rglob("*"):
                if child.is_file():
                    stat = child.stat()
                    seen[child] = (stat.st_mtime_ns, stat.st_size)
        elif root.is_file():
            stat = root.stat()
            seen[root] = (stat.st_mtime_ns, stat.st_size)
    return seen


def _under(path: Path, allowed: Sequence[Path]) -> bool:
    return any(path == a or a in path.parents for a in allowed)


# --- the run -------------------------------------------------------------------


@dataclass
class Scientist:
    """The arc. Every outside edge — home, library, model, terminal — is injected."""

    workdir: Path
    console: Console = field(default_factory=Console)
    home: inventory.Home | None = None
    library: Library | None = None
    chat: ChatFn = proxy_chat
    catalog: gaps.Catalog | None = None
    limit: int = gaps.DEFAULT_LIMIT
    which: inventory.WhichFn = shutil.which
    runner: inventory.RunnerFn = subprocess.run

    def __post_init__(self) -> None:
        self.workdir = Path(self.workdir)
        self.session = Session.load(self.workdir / SESSION_FILE)

    # -- paths ------------------------------------------------------------------

    def _p(self, name: str) -> Path:
        return self.workdir / name

    def _read_json(self, name: str, default: Any = None) -> Any:
        path = self._p(name)
        if not path.is_file():
            return default
        return json.loads(path.read_text(encoding="utf-8"))

    def _allowed(self, phase: str) -> list[Path]:
        allowed = [self._p(SESSION_FILE)]
        allowed += [self._p(rel) for rel in DECLARED_WRITES[phase]]
        if phase == "populate" and self.library is not None:
            allowed.append(self.library.root / STAGED_DIR)
        return allowed

    def _watched(self) -> list[Path]:
        roots = [self.workdir]
        if self.library is not None:
            roots.append(self.library.root)
        return roots

    def _guarded(self, phase: str, work: Callable[[], str]) -> str:
        """Run a phase and refuse to finish it if it wrote outside its declaration."""
        before = _snapshot(self._watched())
        summary = work()
        after = _snapshot(self._watched())
        touched = {p for p in after if before.get(p) != after[p]} | (before.keys() - after.keys())
        allowed = self._allowed(phase)
        stray = sorted(str(p) for p in touched if not _under(p, allowed))
        if stray:
            raise ScientistError(f"{phase} wrote outside its declared paths: {', '.join(stray)}")
        return summary

    # -- phases -----------------------------------------------------------------

    def phase_scan(self) -> str:
        record = inventory.to_record(
            inventory.scan(self.home, which=self.which, runner=self.runner)
        )
        inventory.write_record(record, self._p("inventory.json"), self._p("inventory.md"))
        kinds = sorted({e["kind"] for e in record["entries"]})
        self.console.say(f"  found {len(record['entries'])} entries across {len(kinds)} kinds")
        for kind in kinds:
            count = sum(1 for e in record["entries"] if e["kind"] == kind)
            self.console.say(f"    {kind:14} {count}")
        return f"{len(record['entries'])} entries"

    def phase_gaps(self) -> str:
        record = self._read_json("inventory.json")
        if record is None:
            raise ScientistError("no inventory to rank gaps against — do not skip the scan phase")
        catalog = self.catalog if self.catalog is not None else gaps.load_catalog()
        ranked = gaps.find_gaps(record, catalog, limit=None)
        shown = ranked[: self.limit]
        self._p("gaps.json").parent.mkdir(parents=True, exist_ok=True)
        self._p("gaps.json").write_text(
            json.dumps([g.to_dict() for g in shown], indent=2, sort_keys=True) + "\n", "utf-8"
        )
        self._p("gaps.md").write_text(
            gaps.render_markdown(shown, total=len(ranked)), encoding="utf-8"
        )
        self.console.say(f"  {len(ranked)} missing against {len(catalog.entries)} known; top:")
        for gap in shown:
            self.console.say(f"    {gap.score:6.1f}  {gap.entry.name} ({gap.entry.kind})")
        return f"{len(shown)} of {len(ranked)} gaps shown"

    def phase_interview(self) -> str:
        brief = interview.run_interview(
            self.console.ask,
            inventory=self._read_json("inventory.json") or {},
            gaps=self._read_json("gaps.json") or [],
        )
        interview.write_record(brief, self._p("intent.json"), self._p("intent.md"))
        answered = sum(1 for a in brief.answers if a.status == interview.STATUS_ANSWERED)
        return f"{answered} of {len(brief.answers)} questions answered"

    def phase_plan(self) -> str:
        ledger = plan.Ledger.load(self._p("plan-ledger.json"))
        built = plan.build_plan(
            self._read_json("intent.json"),
            self._read_json("gaps.json") or [],
            ledger=ledger,
        )
        plan.write_record(built, self._p("plan.json"), self._p("plan.md"))
        pending = [item for item in built.items if item.id not in ledger.decisions]
        if not pending:
            self.console.say("  every item already decided — nothing to ask")
        for n, item in enumerate(pending, 1):
            self._decide(item, ledger, n, len(pending))
        accepted = len(ledger.accepted)
        return f"{accepted} accepted, {len(ledger.rejected)} rejected, {len(built.items)} offered"

    def _decide(self, item: plan.PlanItem, ledger: plan.Ledger, n: int, total: int) -> None:
        say = self.console.say
        say("")
        say(f"  [{n}/{total}] {item.name} ({item.kind})")
        say(f"    {item.does}")
        say(f"    {item.why_this_user}")
        say(f"    add:  {item.install}")
        say(f"    undo: {item.undo}")
        say(f"    provenance: {item.provenance}")
        raw = self.console.ask("    accept / reject / skip for now? [a/r/s] ")
        choice = _CHOICES.get((raw or "").strip().lower(), SKIP)
        if choice == ACCEPT:
            # No library here: staging is the populate phase's job, and doing it
            # twice would collide on the name.
            plan.accept(item, ledger)
            say(
                "    accepted — drafted into staged/ later this run, inert until you approve it"
                if item.kind == plan.SKILL_KIND
                else "    accepted — the install line comes back in the report, for you to run"
            )
        elif choice == REJECT:
            plan.reject(item, ledger)
            say("    rejected — it will not be offered again")
        else:
            say("    skipped — it will come back next run")

    def phase_populate(self) -> str:
        ledger = plan.Ledger.load(self._p("plan-ledger.json"))
        record = self._read_json("plan.json") or {}
        accepted = ledger.accepted
        items = [
            plan.PlanItem(**{**raw, "evidence": tuple(raw["evidence"])})
            for raw in record.get("items") or ()
            if raw.get("id") in accepted
        ]
        skill_items = [item for item in items if item.kind == plan.SKILL_KIND]
        if not skill_items:
            self._p("populate.md").parent.mkdir(parents=True, exist_ok=True)
            self._p("populate.md").write_text(
                "# Populate run\n\nNo accepted item is skill-shaped — nothing to draft.\n", "utf-8"
            )
            return "no skill-shaped item accepted"
        if self.library is None:
            self._p("populate.md").write_text(
                "# Populate run\n\nNo skill library configured (`--library`); "
                f"{len(skill_items)} accepted skill-shaped items were not drafted.\n",
                encoding="utf-8",
            )
            self.console.say("  no --library given — skipping the draft step")
            return f"{len(skill_items)} skill-shaped items left undrafted (no library)"
        report = populate.populate(items, self.library, chat=self.chat)
        self._p("populate.md").write_text(populate.render_markdown(report), encoding="utf-8")
        by_name = {item.name: item.id for item in items}
        for staged in report.staged:
            entry = ledger.decisions.get(by_name.get(staged.name, ""))
            if entry is not None:
                entry["staged_path"] = str(staged.path)
        ledger.save()
        for staged in report.staged:
            self.console.say(f"  staged {staged.name} -> {staged.path}")
        for failure in report.failed:
            self.console.say(f"  could not draft {failure['name']}: {failure['reason']}")
        return (
            f"staged={len(report.staged)} already_present={len(report.already_present)} "
            f"failed={len(report.failed)}"
        )

    def phase_report(self) -> str:
        ledger = plan.Ledger.load(self._p("plan-ledger.json"))
        text = self.render_report(ledger)
        self._p("report.md").parent.mkdir(parents=True, exist_ok=True)
        self._p("report.md").write_text(text, encoding="utf-8")
        self.console.say("")
        self.console.say(text)
        return f"report at {self._p('report.md')}"

    def render_report(self, ledger: plan.Ledger) -> str:
        decisions = [ledger.decisions[k] for k in sorted(ledger.decisions)]
        accepted = [d for d in decisions if d["decision"] == plan.DECISION_ACCEPTED]
        rejected = [d for d in decisions if d["decision"] == plan.DECISION_REJECTED]
        staged = [d for d in accepted if d.get("staged_path")]
        undrafted = [d for d in accepted if not d.get("staged_path")]
        # An accepted skill with no staged_path did not draft; calling its
        # "install" a line to run by hand would be wrong — there is no line.
        not_drafted = [d for d in undrafted if d["kind"] == plan.SKILL_KIND]
        by_hand = [d for d in undrafted if d["kind"] != plan.SKILL_KIND]

        lines = ["# Scientist run", "", f"Generated: {datetime.now(UTC).isoformat()}", ""]
        lines += ["## What changed", ""]
        if staged:
            for entry in staged:
                lines.append(f"- drafted **{entry['name']}** into `{entry['staged_path']}`")
        else:
            lines.append("- nothing was written outside this run's own files.")
        lines += ["", "## Staged, awaiting your approval", ""]
        if staged:
            lines.append("These are inert until you approve them. One at a time:")
            lines.append("")
            for entry in staged:
                lines.append(f"- `{self.approval_command(entry['name'])}`")
        else:
            lines.append("Nothing is staged.")
        lines += ["", "## Accepted — run these by hand", ""]
        if by_hand:
            for entry in by_hand:
                lines.append(f"- {entry['name']}: `{entry['install']}`  (undo: `{entry['undo']}`)")
        else:
            lines.append("Nothing.")
        if not_drafted:
            lines += ["", "## Accepted but not drafted", ""]
            lines.append(f"See `{self._p('populate.md')}` for why:")
            lines += [f"- {entry['name']}" for entry in not_drafted]
        lines += ["", "## Rejected — not offered again", ""]
        lines.append(", ".join(d["name"] for d in rejected) if rejected else "Nothing.")
        lines += ["", "## Where the detail is", ""]
        for name in ("inventory.md", "gaps.md", "intent.md", "plan.md", "populate.md"):
            if self._p(name).is_file():
                lines.append(f"- `{self._p(name)}`")
        lines.append("")
        return "\n".join(lines)

    def approval_command(self, name: str) -> str:
        root = self.library.root if self.library is not None else Path("<library>")
        return f"hai-scientist --library {root} --approve {name}"

    # -- the loop ---------------------------------------------------------------

    def run(self, phases: Sequence[str] = PHASES) -> int:
        say = self.console.say
        say(BANNER)
        say("")
        for name in phases:
            if self.session.done(name):
                say(f"[{name}] already done ({self.session.phases[name]['summary']}) — skipping")
                continue
            say(f"[{name}]")
            try:
                summary = self._guarded(name, getattr(self, f"phase_{name}"))
            except (KeyboardInterrupt, EOFError):
                self.session.save()
                say("")
                say(f"interrupted during [{name}] — re-run the same command to resume here.")
                return 130
            self.session.mark(name, summary)
        return 0


# --- entrypoint ----------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="hai-scientist",
        description="Scan this machine, find what it is missing, decide item by item.",
    )
    parser.add_argument("--workdir", type=Path, default=Path("var/scientist"))
    parser.add_argument("--library", type=Path, default=None, help="skill library root")
    parser.add_argument(
        "--scan-only",
        action="store_true",
        help="the periodic checkup: scan and gaps, no questions and nothing else",
    )
    parser.add_argument(
        "--skip", action="append", default=[], choices=PHASES, help="drop a phase (repeatable)"
    )
    parser.add_argument("--restart", action="store_true", help="forget which phases are done")
    parser.add_argument("--limit", type=int, default=gaps.DEFAULT_LIMIT)
    parser.add_argument("--approve", metavar="NAME", help="activate one staged skill and exit")
    args = parser.parse_args(argv)

    library = Library.load(args.library) if args.library else None

    if args.approve:
        if library is None:
            print("--approve needs --library")
            return 2
        try:
            print(f"approved {args.approve} -> {library.approve(args.approve)}")
        except LibraryError as exc:
            print(f"cannot approve {args.approve}: {exc}")
            return 1
        return 0

    if args.restart:
        (args.workdir / SESSION_FILE).unlink(missing_ok=True)

    phases = CHECKUP_PHASES if args.scan_only else PHASES
    phases = tuple(p for p in phases if p not in args.skip)

    scientist = Scientist(workdir=args.workdir, library=library, limit=args.limit)
    try:
        return scientist.run(phases)
    except ScientistError as exc:
        print(f"stopped: {exc}")
        return 1


if __name__ == "__main__":
    import sys

    sys.exit(main())
