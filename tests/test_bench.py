"""S7: an accepted plan item becomes a bench plan, and its verdict comes back."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

from pronis_research.scientist import bench
from pronis_research.scientist import plan as pl


def skill_item(**over) -> pl.PlanItem:
    fields = {
        "id": "skill:load-state",
        "kind": pl.SKILL_KIND,
        "name": "load-state",
        "does": "reloads disk state before acting on it",
        "why_this_user": "because",
        "evidence": ("repos_in_language=2/5 (Python)", "load_bearing=4"),
        "install": "hai-scientist --approve load-state",
        "undo": "rm -rf .claude/skills/load-state",
        "provenance": pl.PROVENANCE_OWNER,
    }
    fields.update(over)
    return pl.PlanItem(**fields)


def inventory_with(*repos: tuple[str, str]) -> dict:
    """`repos` is `(path, primary_language)` pairs."""
    return {
        "entries": [
            {
                "kind": "git_repo",
                "name": Path(p).name,
                "source": p,
                "detail": {"primary_language": lang},
            }
            for p, lang in repos
        ]
    }


def taskset_with(*repos: str) -> dict:
    return {
        "kept": [
            {"turn_id": f"t{i}", "repo": r, "transcript": f"/tr/{i}.jsonl"}
            for i, r in enumerate(repos)
        ],
        "rejected": {"no_gate": 3},
    }


# --- reading the claim back off the item's evidence -----------------------------


def test_item_languages_reads_the_scored_observable():
    assert bench.item_languages(skill_item()) == frozenset({"Python"})
    assert bench.item_languages(skill_item(evidence=("repos_in_language=0/3 (any)",))) is None
    assert bench.item_languages(skill_item(evidence=("load_bearing=4",))) is None


def test_repos_for_matches_language_and_falls_open_when_unrestricted(tmp_path):
    py_repo, ts_repo = str(tmp_path / "py"), str(tmp_path / "ts")
    inventory = inventory_with((py_repo, "Python"), (ts_repo, "TypeScript"))

    matched = bench.repos_for(skill_item(), inventory)
    assert matched == [Path(py_repo)]

    unrestricted = bench.repos_for(skill_item(evidence=("load_bearing=4",)), inventory)
    assert {str(p) for p in unrestricted} == {py_repo, ts_repo}


def test_scope_taskset_keeps_only_the_named_repos(tmp_path):
    keep, drop = str(tmp_path / "keep"), str(tmp_path / "drop")
    full = taskset_with(keep, drop, keep)

    scoped = bench.scope_taskset(full, [Path(keep)])

    assert [r["repo"] for r in scoped["kept"]] == [keep, keep]
    assert scoped["rejected"] == {"no_gate": 3}


# --- building the plan (data only) ----------------------------------------------


def test_bench_variants_holds_the_model_fixed_and_varies_only_the_skill():
    variants = bench.bench_variants(
        skill_item(), "/library/staged/load-state", model="claude-sonnet-5"
    )

    assert set(variants) == {"control", "with-load-state"}
    assert variants["control"] == {"model": "claude-sonnet-5"}
    assert variants["with-load-state"] == {
        "model": "claude-sonnet-5",
        "skills": {"load-state": "/library/staged/load-state"},
    }


def test_bench_variants_refuses_a_kind_the_harness_cannot_express():
    cli_item = skill_item(kind="cli", name="rg")
    with pytest.raises(bench.BenchBridgeError, match="cannot be expressed"):
        bench.bench_variants(cli_item, "/anything", model="claude-sonnet-5")


def test_bench_variants_refuses_an_unstaged_item():
    with pytest.raises(bench.BenchBridgeError, match="not run"):
        bench.bench_variants(skill_item(), "", model="claude-sonnet-5")


def test_render_plan_toml_round_trips_through_the_real_parser(tmp_path):
    text = bench.render_plan_toml(
        skill_item(),
        "/library/staged/load-state",
        model="claude-sonnet-5",
        taskset=tmp_path / "taskset.json",
        results=tmp_path / "results.jsonl",
        report=tmp_path / "report.md",
        repeats=3,
    )

    parsed = tomllib.loads(text)

    assert parsed["plan"]["name"] == "adopt-load-state"
    assert parsed["plan"]["repeats"] == 3
    assert parsed["plan"]["taskset"] == str(tmp_path / "taskset.json")
    # `control` is first, so hai-os's `load_plan` twins it for the noise floor —
    # never the treatment lane, which is the one under test.
    assert list(parsed["variants"]) == ["control", "with-load-state"]
    assert parsed["variants"]["control"] == {"model": "claude-sonnet-5"}
    assert parsed["variants"]["with-load-state"]["skills"] == {
        "load-state": "/library/staged/load-state"
    }


def test_render_plan_toml_escapes_a_quote_in_a_path(tmp_path):
    odd = tmp_path / 'weird"dir'
    text = bench.render_plan_toml(
        skill_item(),
        str(odd),
        model="claude-sonnet-5",
        taskset=tmp_path / "t.json",
        results=tmp_path / "r.jsonl",
        report=tmp_path / "r.md",
    )
    parsed = tomllib.loads(text)
    assert parsed["variants"]["with-load-state"]["skills"]["load-state"] == str(odd)


# --- the verdict, read back off a finished report -------------------------------


def test_parse_verdict_extracts_only_the_verdict_section():
    report = (
        "# adopt-load-state\n\n5 rows.\n\n"
        "## Gate pass rate\n\n| a | b |\n\n"
        "## Verdict\n\n"
        "**no difference detectable at this sample size.** the gap is 0.02.\n"
        "\n"
        "## Something else\n\nignored\n"
    )
    assert bench.parse_verdict(report) == [
        "**no difference detectable at this sample size.** the gap is 0.02."
    ]


def test_parse_verdict_is_empty_when_the_report_has_no_verdict_section():
    assert bench.parse_verdict("# just a title\n\nnothing here\n") == []


# --- writing evidence back onto the ledger --------------------------------------


def test_record_bench_evidence_and_mark_untestable_write_onto_the_ledger(tmp_path):
    ledger = pl.Ledger(path=tmp_path / "ledger.json")
    item = skill_item()
    pl.accept(item, ledger)

    bench.record_bench_evidence(
        ledger,
        item.id,
        tested=True,
        verdict=["**wins.**"],
        plan_path="p.toml",
        at="2026-09-06T00:00:00+00:00",
    )
    reloaded = pl.Ledger.load(ledger.path)
    assert reloaded.decisions[item.id]["bench"] == {
        "tested": True,
        "reason": "",
        "verdict": ["**wins.**"],
        "plan": "p.toml",
        "recorded_at": "2026-09-06T00:00:00+00:00",
    }

    other = skill_item(id="skill:other", name="other")
    pl.accept(other, ledger)
    bench.mark_untestable(
        ledger, other, "no gradeable turns in the repos this item claims to serve"
    )
    assert ledger.decisions[other.id]["bench"]["tested"] is False


def test_record_bench_evidence_refuses_an_item_with_no_decision(tmp_path):
    ledger = pl.Ledger(path=tmp_path / "ledger.json")
    with pytest.raises(bench.BenchBridgeError, match="no ledger decision"):
        bench.record_bench_evidence(ledger, "skill:nope", tested=False, reason="x")


# --- prepare(): the whole pass over an accepted plan -----------------------------


def test_prepare_writes_a_plan_for_a_staged_skill_with_matching_turns(tmp_path):
    ledger = pl.Ledger(path=tmp_path / "ledger.json")
    item = skill_item()
    pl.accept(item, ledger)
    ledger.decisions[item.id]["staged_path"] = str(tmp_path / "staged" / "load-state")

    repo = str(tmp_path / "repo")
    inventory = inventory_with((repo, "Python"))
    full_taskset = taskset_with(repo, str(tmp_path / "other-lang-repo"))

    result = bench.prepare(
        ledger,
        [item],
        inventory_record=inventory,
        full_taskset=full_taskset,
        out_dir=tmp_path / "out",
        model="claude-sonnet-5",
        repeats=2,
    )

    assert result["untestable"] == []
    (job,) = result["prepared"]
    assert job["turns"] == 1
    assert job["repos"] == 1
    plan_path = Path(job["plan"])
    assert plan_path.is_file()
    parsed = tomllib.loads(plan_path.read_text())
    assert parsed["plan"]["repeats"] == 2
    taskset_path = Path(job["taskset"])
    assert json.loads(taskset_path.read_text())["kept"] == [
        {"turn_id": "t0", "repo": repo, "transcript": "/tr/0.jsonl"}
    ]
    # Not marked untestable — the ledger only gains the bench key once a real
    # report is ingested.
    assert "bench" not in ledger.decisions[item.id]


def test_prepare_marks_untestable_for_wrong_kind_unstaged_and_empty_corpus(tmp_path):
    ledger = pl.Ledger(path=tmp_path / "ledger.json")

    cli_item = skill_item(id="cli:rg", kind="cli", name="rg")
    unstaged = skill_item(id="skill:unstaged", name="unstaged")
    empty_corpus = skill_item(
        id="skill:lonely", name="lonely", evidence=("repos_in_language=0/1 (Rust)",)
    )
    for it in (cli_item, unstaged, empty_corpus):
        pl.accept(it, ledger)
    ledger.decisions[empty_corpus.id]["staged_path"] = str(tmp_path / "staged" / "lonely")

    result = bench.prepare(
        ledger,
        [cli_item, unstaged, empty_corpus],
        inventory_record=inventory_with((str(tmp_path / "repo"), "Python")),
        full_taskset=taskset_with(str(tmp_path / "repo")),
        out_dir=tmp_path / "out",
        model="claude-sonnet-5",
    )

    assert result["prepared"] == []
    reasons = {u["item_id"]: u["reason"] for u in result["untestable"]}
    assert "not expressible" in reasons[cli_item.id]
    assert "not staged" in reasons[unstaged.id]
    assert "no gradeable turns" in reasons[empty_corpus.id]
    for it in (cli_item, unstaged, empty_corpus):
        assert ledger.decisions[it.id]["bench"]["tested"] is False


def test_prepare_skips_an_item_that_already_has_bench_evidence(tmp_path):
    ledger = pl.Ledger(path=tmp_path / "ledger.json")
    item = skill_item()
    pl.accept(item, ledger)
    ledger.decisions[item.id]["staged_path"] = str(tmp_path / "staged" / "load-state")
    bench.record_bench_evidence(ledger, item.id, tested=True, verdict=["already tested"])

    result = bench.prepare(
        ledger,
        [item],
        inventory_record=inventory_with((str(tmp_path / "repo"), "Python")),
        full_taskset=taskset_with(str(tmp_path / "repo")),
        out_dir=tmp_path / "out",
        model="claude-sonnet-5",
    )

    assert result == {"prepared": [], "untestable": []}
    assert ledger.decisions[item.id]["bench"]["verdict"] == ["already tested"]


# --- the CLI end to end ----------------------------------------------------------


def test_main_prepares_then_ingests_a_report(tmp_path, capsys):
    ledger_path = tmp_path / "ledger.json"
    ledger = pl.Ledger(path=ledger_path)
    item = skill_item()
    pl.accept(item, ledger)
    ledger.decisions[item.id]["staged_path"] = str(tmp_path / "staged" / "load-state")
    ledger.save()

    repo = str(tmp_path / "repo")
    plan_json = tmp_path / "plan.json"
    plan_json.write_text(json.dumps({"items": [item.to_dict()]}))
    inventory_json = tmp_path / "inventory.json"
    inventory_json.write_text(json.dumps(inventory_with((repo, "Python"))))
    taskset_json = tmp_path / "taskset.json"
    taskset_json.write_text(json.dumps(taskset_with(repo)))
    out_dir = tmp_path / "out"

    rc = bench.main(
        [
            "--ledger", str(ledger_path),
            "--plan", str(plan_json),
            "--inventory", str(inventory_json),
            "--taskset", str(taskset_json),
            "--out-dir", str(out_dir),
        ]
    )
    assert rc == 0
    printed = capsys.readouterr().out
    assert "1 item(s) prepared" in printed

    report_path = out_dir / "skill-load-state" / "report.md"
    report_path.write_text("# plan\n\n## Verdict\n\n**wins.**\n")

    rc = bench.main(
        [
            "--ledger", str(ledger_path),
            "--ingest-report", str(report_path),
            "--item-id", item.id,
        ]
    )
    assert rc == 0
    reloaded = pl.Ledger.load(ledger_path)
    assert reloaded.decisions[item.id]["bench"]["verdict"] == ["**wins.**"]
    assert reloaded.decisions[item.id]["bench"]["tested"] is True
