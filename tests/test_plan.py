"""S3: the plan is data — it cites this machine, and it cannot install anything."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from pronis_research.scientist import plan as pl
from pronis_research.skills import STAGED_DIR, Library
from pronis_research.taint import TAINT
from tests.test_skills import seeded  # noqa: F401


def gap(**over) -> dict:
    entry = {
        "id": "cli:rg",
        "kind": "cli",
        "name": "rg",
        "why": "Search is the one thing every session does.",
        "score": 13.5,
        "observables": ["repos_in_language=4/6 (Python)", "load_bearing=5"],
        "install": "cargo install ripgrep",
        "undo": "cargo uninstall ripgrep",
        "annotations": {"opinion": "worth it"},
    }
    entry.update(over)
    return entry


def brief(**distillation) -> dict:
    return {"generated_at": "2026-09-06T00:00:00+00:00", "distillation": distillation}


def item(**over) -> pl.PlanItem:
    fields = {
        "id": "cli:rg",
        "kind": "cli",
        "name": "rg",
        "does": "greps a tree fast",
        "why_this_user": "because",
        "evidence": ("repos_in_language=4/6 (Python)",),
        "install": "cargo install ripgrep",
        "undo": "cargo uninstall ripgrep",
        "provenance": pl.PROVENANCE_OWNER,
    }
    fields.update(over)
    return pl.PlanItem(**fields)


def test_an_item_cites_this_machine_and_carries_a_reversible_step():
    built = pl.build_plan(brief(), [gap()], generated_at="2026-09-06T00:00:00+00:00")

    (only,) = built.items
    assert only.evidence == ("repos_in_language=4/6 (Python)", "load_bearing=5")
    # The why is the curated reason plus the observables that produced it, never a pitch.
    assert only.why_this_user.startswith("Search is the one thing every session does.")
    assert "On this machine: repos_in_language=4/6 (Python); load_bearing=5." in only.why_this_user
    assert (only.install, only.undo) == ("cargo install ripgrep", "cargo uninstall ripgrep")
    assert only.provenance == pl.PROVENANCE_OWNER
    # Advisory, and nothing above branched on it.
    assert only.annotations == {"opinion": "worth it", "confidence": "high"}
    assert "cargo install ripgrep" in pl.render_markdown(built)


def test_an_item_without_evidence_is_refused():
    with pytest.raises(pl.PlanError, match="no evidence"):
        item(evidence=())
    with pytest.raises(pl.PlanError, match="reversible"):
        item(undo="")


def test_web_sourced_item_is_external_untrusted_and_cannot_be_auto_accepted():
    fetched = gap(
        id="cli:some-tool",
        name="some-tool",
        observables=[],
        sources=[{"url": "https://example.invalid/docs", "taint": TAINT}],
    )
    stamped = gap(id="cli:other-tool", name="other-tool", taint=TAINT)

    built = pl.build_plan(brief(), [], external=[fetched, stamped])

    assert [i.provenance for i in built.items] == [pl.PROVENANCE_EXTERNAL] * 2
    # The source is the evidence when the web is where it came from, and it says so.
    assert built.items[0].evidence == (f"source=https://example.invalid/docs ({TAINT})",)
    with pytest.raises(pl.PlanError, match="never be auto-accepted"):
        item(provenance=pl.PROVENANCE_EXTERNAL, auto_accept=True)
    # The same field on owner-derived material is merely unused, not refused.
    assert item(auto_accept=True).auto_accept is True


def test_the_module_never_shells_out_to_an_installer():
    """The seam of the whole lane, asserted against the source, not the docstring."""
    source = Path(pl.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)

    forbidden_modules = {"subprocess", "os", "pty", "sh", "commands", "pip", "asyncio"}
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert not imported & forbidden_modules, sorted(imported & forbidden_modules)

    called: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name):
            called.add(func.id)
        elif isinstance(func, ast.Attribute):
            called.add(func.attr)
    # `approve` alongside: activation is never this module's move either.
    assert not called & {
        "system", "popen", "spawn", "run", "Popen", "check_call", "eval", "exec", "approve"
    }


def test_accepting_a_skill_item_stages_it_and_never_activates(seeded: Path, tmp_path: Path):  # noqa: F811
    library = Library.load(seeded)
    ledger = pl.Ledger.load(tmp_path / "ledger.json")
    built = pl.build_plan(
        brief(),
        [
            gap(
                id="skill:requirements-clarity",
                kind="skill",
                name="requirements-clarity",
                description="Draw out what a request explicitly does not include",
                install="copy the skill into ~/.claude/skills/",
                undo="delete ~/.claude/skills/requirements-clarity",
            )
        ],
    )
    (only,) = built.items

    entry = pl.accept(only, ledger, library=library, at="2026-09-06T00:00:00+00:00")

    assert (seeded / STAGED_DIR / "requirements-clarity" / "SKILL.md").is_file()
    assert entry["staged_path"] == str(seeded / STAGED_DIR / "requirements-clarity")
    # Staged, and still not routable: approval is the owner's separate, later act.
    reloaded = Library.load(seeded)
    assert "requirements-clarity" in reloaded.staged
    assert "requirements-clarity" not in reloaded.active
    assert not (seeded / "requirements-clarity").exists()
    # Recorded with the field S5 fills in once it can measure use.
    assert entry["decision"] == pl.DECISION_ACCEPTED
    assert entry["used"] == "unknown"
    assert entry["provenance"] == pl.PROVENANCE_OWNER
    on_disk = json.loads((tmp_path / "ledger.json").read_text(encoding="utf-8"))
    assert on_disk["decisions"] == [entry]


def test_rejecting_an_item_keeps_the_next_run_from_proposing_it(tmp_path: Path):
    path = tmp_path / "ledger.json"
    first = pl.build_plan(brief(), [gap(), gap(id="cli:fd", name="fd")])
    ledger = pl.Ledger.load(path)

    pl.reject(first.items[0], ledger, note="I use ugrep")

    assert ledger.rejected == {"cli:rg"}
    # A later run reads the ledger back off disk and does not re-propose it.
    next_run = pl.build_plan(
        brief(), [gap(), gap(id="cli:fd", name="fd")], ledger=pl.Ledger.load(path)
    )
    assert [i.id for i in next_run.items] == ["cli:fd"]
    assert ledger.decisions["cli:rg"]["note"] == "I use ugrep"


def test_the_brief_drops_what_the_owner_ruled_out_and_quotes_what_he_asked_for():
    answers = brief(
        why_1="I want rg because grepping the vault is what I do all day",
        not_do="do not touch fd, I have my own finder",
    )

    built = pl.build_plan(answers, [gap(), gap(id="cli:fd", name="fd")])

    assert [i.id for i in built.items] == ["cli:rg"]
    assert 'You said: "I want rg because grepping the vault' in built.items[0].why_this_user
