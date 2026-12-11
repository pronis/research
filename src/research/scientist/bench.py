"""S7: an accepted plan item is a claim; this turns the claim into a bench run.

S3 writes an item's ``why_this_user`` as prose and stops — nothing here or
there ever measured whether adopting it actually helped. pronis's
``machine/bench/plan.py`` (X5) can replay the owner's own past turns against
two harness configurations and report a verdict that refuses to call noise a
result. This module is the join: an accepted, staged item becomes that
plan's two variants — the repo copy as it is, and the repo copy with the item
added — over a task set scoped to the repos the item's own evidence says it
serves; the finished report's verdict comes back onto the same ledger entry
S3 already writes, under a new ``bench`` key, so a plan.md render downstream
can show "tested: no difference detectable" instead of silence.

**Only a skill-kind item is expressible.** pronis's ``HarnessVariant`` writes
its bundle into the repo copy alone — ``claude_md`` and a ``skills`` mapping,
never anything under ``~/.claude`` (its own docstring is explicit: "never in
``~/.claude``"). A staged skill's directory is exactly a ``skills`` entry; a
CLI, an MCP server or a plugin lives outside any repo copy, so the harness has
no seam to carry it and this module never claims one. That is not a gap to
close later — it is `mark_untestable`, in the words the whole scientist lane
already uses for a candidate the plan cannot support, on this item's ledger
entry, cited with the reason rather than assumed good.

Building the plan is pure data assembly, S3's own rule applied one level
up: nothing here shells out, runs a model, or touches the network. The bench
run itself — the thing that spends money and hours — is the owner's own
command, printed for him to run; `main`'s `--ingest-report` reads back
whatever `plan.py`'s finished ``report.md`` says and is the only path that
writes evidence onto an item.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .plan import SKILL_KIND, Ledger, PlanItem

# The key this module owns on a ledger decision. S3 never writes it and never
# reads it back.
BENCH_KEY = "bench"

_LANGUAGES_RE = re.compile(r"repos_in_language=\d+/\d+ \((.*)\)")
_VERDICT_HEADING = "## Verdict"


class BenchBridgeError(Exception):
    """The item cannot be turned into a bench plan, or there is nowhere to
    write the verdict back to."""


# --- reading the claim back out of the item's own evidence ---------------------


def item_languages(item: PlanItem) -> frozenset[str] | None:
    """The languages `gaps.py` scored this item against, read back from its own
    `repos_in_language=N/M (lang1,lang2)` observable. `None` means the entry is
    not language-restricted — every repo is in scope, the same reading
    `gaps._score` gives an empty `entry.languages`. `(any)` is that same case
    spelled out, from an item built with an empty language set."""
    for observable in item.evidence:
        match = _LANGUAGES_RE.match(observable)
        if match is None:
            continue
        inside = match.group(1)
        if inside == "any":
            return None
        return frozenset(lang.strip() for lang in inside.split(",") if lang.strip())
    return None


def repos_for(item: PlanItem, inventory_record: Mapping[str, Any]) -> list[Path]:
    """The repos this item's evidence says it serves — S0's `git_repo` entries
    whose `primary_language` is one of `item_languages`, or every repo on
    record if the item is not language-restricted."""
    wanted = item_languages(item)
    repos: list[Path] = []
    for entry in inventory_record.get("entries") or ():
        if entry.get("kind") != "git_repo":
            continue
        source = entry.get("source")
        if not source:
            continue
        lang = (entry.get("detail") or {}).get("primary_language")
        if wanted is None or lang in wanted:
            repos.append(Path(source))
    return repos


def scope_taskset(full_taskset: Mapping[str, Any], repos: Sequence[Path]) -> dict[str, Any]:
    """`taskset.py`'s own output, kept only where `repo` resolves to one of
    `repos` — the corpus this item's own evidence, not a guess, says it serves."""
    wanted = {str(Path(r).resolve()) for r in repos}
    kept = [
        dict(record)
        for record in full_taskset.get("kept") or ()
        if str(Path(str(record.get("repo", ""))).resolve()) in wanted
    ]
    return {"kept": kept, "rejected": dict(full_taskset.get("rejected") or {})}


# --- building the plan (data only) ---------------------------------------------


def variant_names(item: PlanItem) -> tuple[str, str]:
    """`(control, treatment)` — control is first so bench's own self-comparison
    lane, which clones `variants[0]`, measures the noise floor of the
    unmodified repo rather than of the change under test."""
    return "control", f"with-{item.name}"


def bench_variants(item: PlanItem, staged_path: str, *, model: str) -> dict[str, dict[str, Any]]:
    """The two `[variants.<name>]` tables `plan.load_plan` (pronis) parses —
    same model both lanes, the staged skill directory the only difference."""
    if item.kind != SKILL_KIND:
        raise BenchBridgeError(
            f"{item.id}: kind {item.kind!r} cannot be expressed as a bench harness "
            "variant — only a skill lands inside the repo copy HarnessVariant writes "
            "into; a cli/mcp_server/plugin change lives under ~/.claude, which the "
            "harness never touches"
        )
    if not staged_path:
        raise BenchBridgeError(f"{item.id}: no staged_path on the ledger — populate has not run")
    control, treatment = variant_names(item)
    return {
        control: {"model": model},
        treatment: {"model": model, "skills": {item.name: staged_path}},
    }


def _toml_str(value: str) -> str:
    escaped = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def render_plan_toml(
    item: PlanItem,
    staged_path: str,
    *,
    model: str,
    taskset: Path,
    results: Path,
    report: Path,
    repeats: int = 5,
    name: str | None = None,
) -> str:
    """The plan file itself, in the shape `plan.load_plan` (pronis) reads: one
    `[plan]` table naming this item's own task set, and one
    `[variants.<name>]` table per lane `bench_variants` built."""
    variants = bench_variants(item, staged_path, model=model)
    lines = [
        "[plan]",
        f"name = {_toml_str(name or f'adopt-{item.name}')}",
        f"taskset = {_toml_str(str(taskset))}",
        f"repeats = {repeats}",
        f"results = {_toml_str(str(results))}",
        f"report = {_toml_str(str(report))}",
        "",
    ]
    for variant_name, table in variants.items():
        lines.append(f"[variants.{variant_name}]")
        lines.append(f"model = {_toml_str(table['model'])}")
        skills = table.get("skills") or {}
        if skills:
            lines.append(f"[variants.{variant_name}.skills]")
            for skill_name, path in skills.items():
                lines.append(f"{_toml_str(skill_name)} = {_toml_str(str(path))}")
        lines.append("")
    return "\n".join(lines)


# --- the verdict, read back off a finished report -------------------------------


def parse_verdict(report_text: str) -> list[str]:
    """The `## Verdict` section of a bench `report.md`, verbatim — this module
    never re-derives a winner, only carries the one the harness already
    refused to overstate."""
    lines = report_text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == _VERDICT_HEADING), None)
    if start is None:
        return []
    verdict: list[str] = []
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        if line.strip():
            verdict.append(line.rstrip())
    return verdict


def record_bench_evidence(
    ledger: Ledger,
    item_id: str,
    *,
    tested: bool,
    verdict: Sequence[str] = (),
    reason: str = "",
    plan_path: str | None = None,
    at: str | None = None,
) -> dict[str, Any]:
    """Write this item's bench evidence onto its own ledger decision — the
    same decision S3 recorded, one more key, never a second ledger."""
    entry = ledger.decisions.get(item_id)
    if entry is None:
        raise BenchBridgeError(f"{item_id}: no ledger decision to attach bench evidence to")
    entry[BENCH_KEY] = {
        "tested": tested,
        "reason": reason,
        "verdict": list(verdict),
        "plan": plan_path,
        "recorded_at": at or datetime.now(UTC).isoformat(),
    }
    if ledger.path is not None:
        ledger.save()
    return entry[BENCH_KEY]


def mark_untestable(
    ledger: Ledger, item: PlanItem, reason: str, *, at: str | None = None
) -> dict[str, Any]:
    """An item that cannot be tested is marked so, not assumed good and not
    silently skipped — the honest answer this whole bridge exists to protect."""
    return record_bench_evidence(ledger, item.id, tested=False, reason=reason, at=at)


def _slug(item_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", item_id).strip("-") or "item"


# --- the surface: prepare every unproven accepted item, or ingest one result ----


def prepare(
    ledger: Ledger,
    items: Sequence[PlanItem],
    *,
    inventory_record: Mapping[str, Any],
    full_taskset: Mapping[str, Any],
    out_dir: Path,
    model: str,
    repeats: int = 5,
) -> dict[str, list[dict[str, Any]]]:
    """For every accepted item with no `bench` evidence yet: a skill item with
    turns to draw from gets a plan.toml and a scoped task set, under
    `"prepared"`; everything else — the wrong kind, not yet staged, or
    nothing gradeable in the repos it claims to serve — is marked untestable
    on the ledger, cited with the reason, and returned under `"untestable"`,
    so it is never silently proposed as proven."""
    prepared: list[dict[str, Any]] = []
    untestable: list[dict[str, Any]] = []

    def _skip(reason: str) -> None:
        mark_untestable(ledger, item, reason)
        untestable.append({"item_id": item.id, "reason": reason})

    for item in items:
        entry = ledger.decisions.get(item.id)
        if entry is None or BENCH_KEY in entry:
            continue
        if item.kind != SKILL_KIND:
            _skip(f"kind {item.kind!r} is not expressible as a bench harness variant")
            continue
        staged_path = entry.get("staged_path")
        if not staged_path:
            _skip("not staged yet — populate has not run")
            continue
        repos = repos_for(item, inventory_record)
        scoped = scope_taskset(full_taskset, repos)
        if not scoped["kept"]:
            _skip("no gradeable turns in the repos this item claims to serve")
            continue
        item_dir = out_dir / _slug(item.id)
        item_dir.mkdir(parents=True, exist_ok=True)
        taskset_path = item_dir / "taskset.json"
        taskset_path.write_text(
            json.dumps(scoped, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        plan_path = item_dir / "plan.toml"
        plan_path.write_text(
            render_plan_toml(
                item,
                staged_path,
                model=model,
                taskset=taskset_path,
                results=item_dir / "results.jsonl",
                report=item_dir / "report.md",
                repeats=repeats,
            ),
            encoding="utf-8",
        )
        prepared.append(
            {
                "item_id": item.id,
                "plan": str(plan_path),
                "taskset": str(taskset_path),
                "report": str(item_dir / "report.md"),
                "turns": len(scoped["kept"]),
                "repos": len(repos),
            }
        )
    return {"prepared": prepared, "untestable": untestable}


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="pronis-bench-bridge",
        description="Turn an accepted plan item into a bench plan, or ingest its finished verdict.",
    )
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--plan", type=Path, help="S3's plan.json")
    parser.add_argument("--inventory", type=Path, help="S0's inventory.json")
    parser.add_argument("--taskset", type=Path, help="the full task set X5's taskset.py built")
    parser.add_argument("--out-dir", type=Path, default=Path("var/bench"))
    parser.add_argument("--model", default="claude-sonnet-5")
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--ingest-report", type=Path, help="a finished bench report.md")
    parser.add_argument("--item-id", help="required with --ingest-report")
    args = parser.parse_args(argv)

    ledger = Ledger.load(args.ledger)

    if args.ingest_report:
        if not args.item_id:
            parser.error("--ingest-report needs --item-id")
        verdict = parse_verdict(args.ingest_report.read_text(encoding="utf-8"))
        record_bench_evidence(
            ledger,
            args.item_id,
            tested=True,
            verdict=verdict,
            plan_path=str(args.ingest_report),
        )
        print(f"recorded bench verdict for {args.item_id}: {verdict[0] if verdict else '(empty)'}")
        return 0

    if not args.plan:
        parser.error("--plan is required unless --ingest-report is given")
    plan_record = json.loads(args.plan.read_text(encoding="utf-8"))
    accepted = ledger.accepted
    items = [
        PlanItem(**{**raw, "evidence": tuple(raw["evidence"])})
        for raw in plan_record.get("items") or ()
        if raw.get("id") in accepted
    ]
    inventory_record = (
        json.loads(args.inventory.read_text(encoding="utf-8")) if args.inventory else {}
    )
    full_taskset = (
        json.loads(args.taskset.read_text(encoding="utf-8")) if args.taskset else {"kept": []}
    )

    args.out_dir.mkdir(parents=True, exist_ok=True)
    result = prepare(
        ledger,
        items,
        inventory_record=inventory_record,
        full_taskset=full_taskset,
        out_dir=args.out_dir,
        model=args.model,
        repeats=args.repeats,
    )
    for job in result["prepared"]:
        print(f"{job['item_id']}: {job['turns']} turn(s) across {job['repos']} repo(s)")
        print(f"  run:   python <pronis>/machine/bench/plan.py {job['plan']}")
        print(
            f"  then:  pronis-bench-bridge --ledger {args.ledger} "
            f"--ingest-report {job['report']} --item-id {job['item_id']}"
        )
    for skip in result["untestable"]:
        print(f"{skip['item_id']}: untestable — {skip['reason']}")
    print(
        f"{len(result['prepared'])} item(s) prepared for a bench run, "
        f"{len(result['untestable'])} marked untestable"
    )
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
