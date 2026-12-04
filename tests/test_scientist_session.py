"""S6: the one command that runs S0-S5 as a human-present, resumable arc.

Every run here is scripted end to end — a synthetic home, a synthetic catalog,
an in-process docs server, a scripted model and a scripted terminal — so the
whole arc is exercised with no real machine, no live web and no tty.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pronis_research.scientist import __main__ as session
from pronis_research.scientist import gaps
from pronis_research.scientist import inventory as inv
from pronis_research.taint import TAINT
from tests.test_populate import DocsHandler, draft, scripted_by_task
from tests.test_skills import seeded  # noqa: F401


def synthetic_home(tmp_path: Path) -> inv.Home:
    """A machine with one skill and nothing else — the stranger S1 has most to say to."""
    claude_dir = tmp_path / "home" / ".claude"
    (claude_dir / "skills" / "commit-work").mkdir(parents=True, exist_ok=True)
    (claude_dir / "skills" / "commit-work" / "SKILL.md").write_text(
        "---\nname: commit-work\ndescription: Commit the current work\n---\n\nDo it.\n",
        encoding="utf-8",
    )
    return inv.Home(
        claude_dir=claude_dir,
        claude_config=tmp_path / "home" / ".claude.json",
        settings_path=claude_dir / "settings.json",
        github_dir=tmp_path / "home" / "GitHub",
        models_dir=tmp_path / "home" / "models",
    )


def synthetic_catalog(docs_base: str) -> gaps.Catalog:
    """Two entries: one skill-shaped with primary docs, one CLI to run by hand."""
    return gaps.Catalog(
        setups=("alex",),
        entries=(
            gaps.CatalogEntry(
                id="skill:caddy-reverse-proxy",
                kind="skill",
                name="caddy-reverse-proxy",
                description="Put a site behind Caddy",
                setups=("alex",),
                load_bearing=5,
                why="You host things and terminate TLS by hand every time.",
                install="learn-first drafts it from the vendor docs",
                undo="delete the staged skill directory",
                docs=(f"{docs_base}/caddy",),
            ),
            gaps.CatalogEntry(
                id="cli:ripgrep",
                kind="cli",
                name="ripgrep",
                description="Fast recursive search",
                setups=("alex",),
                load_bearing=3,
                why="Every repo search you run is slower than it needs to be.",
                install="cargo install ripgrep",
                undo="cargo uninstall ripgrep",
            ),
        ),
    )


class ScriptedConsole:
    """A queue of answers and a transcript, standing in for stdin/stdout."""

    def __init__(self, answers: list[str]):
        self.answers = list(answers)
        self.asked: list[str] = [""][:0]
        self.said: list[str] = []

    def ask(self, prompt: str) -> str:
        self.asked.append(prompt)
        if not self.answers:
            raise EOFError("the scripted console ran out of answers")
        return self.answers.pop(0)

    def say(self, text: str) -> None:
        self.said.append(str(text))

    @property
    def console(self) -> session.Console:
        return session.Console(ask=self.ask, say=self.say)

    @property
    def output(self) -> str:
        return "\n".join(self.said)


# One answer per S2 question, in order.
INTERVIEW = [
    "shipping a local AI OS",
    "the setup work between having an idea and running it",
    "because every project restarts the same plumbing",
    "no new cloud services",
    "it invented a config file that did not exist",
    "everything is python and runs offline",
]


def make_scientist(tmp_path: Path, library_root: Path, base: str, answers: list[str]):
    scripted = ScriptedConsole(answers)
    scientist = session.Scientist(
        workdir=tmp_path / "var",
        console=scripted.console,
        home=synthetic_home(tmp_path),
        library=_library(library_root),
        chat=scripted_by_task({"caddy-reverse-proxy": draft("caddy-reverse-proxy")}),
        catalog=synthetic_catalog(base),
        which=lambda name: None,
        runner=_no_subprocess,
    )
    return scientist, scripted


def _library(root: Path):
    from pronis_research.skills import Library

    return Library.load(root)


def _no_subprocess(cmd, **kwargs):
    raise AssertionError(f"the session shelled out: {cmd}")


def test_a_scripted_end_to_end_run_reports_the_expected_staged_item(
    tmp_path: Path, seeded: Path, make_server  # noqa: F811
):
    with make_server(DocsHandler) as base:
        scientist, scripted = make_scientist(tmp_path, seeded, base, [*INTERVIEW, "a", "a"])
        assert scientist.run() == 0

    report = (tmp_path / "var" / "report.md").read_text(encoding="utf-8")
    # The skill-shaped acceptance was drafted and is staged, inert.
    assert "drafted **caddy-reverse-proxy**" in report
    assert "--approve caddy-reverse-proxy" in report
    assert (seeded / "staged" / "caddy-reverse-proxy" / "SKILL.md").is_file()
    # The CLI acceptance is not installed — it comes back as a line to run.
    assert "ripgrep: `cargo install ripgrep`" in report
    assert scientist.which("cargo") is None
    # And the run said so before asking anything.
    assert "Nothing is installed" in scripted.output.split("[scan]")[0]


def test_it_resumes_at_the_plan_after_an_interruption_rather_than_re_interviewing(
    tmp_path: Path, seeded: Path, make_server  # noqa: F811
):
    with make_server(DocsHandler) as base:
        # The scripted console runs out right after the interview: the first
        # plan prompt raises EOFError, which is a person walking away.
        first, said_first = make_scientist(tmp_path, seeded, base, list(INTERVIEW))
        assert first.run() == 130
        assert any("What are you" in q or "?" in q for q in said_first.asked)
        interview_questions = len(said_first.asked)

        second, said_second = make_scientist(tmp_path, seeded, base, ["a", "r"])
        assert second.run() == 0

    # Not one interview question was asked again; the two prompts were decisions.
    assert len(said_second.asked) == 2
    assert all("accept / reject / skip" in q for q in said_second.asked)
    assert interview_questions == len(INTERVIEW) + 1
    intent = json.loads((tmp_path / "var" / "intent.json").read_text(encoding="utf-8"))
    assert [a["response"] for a in intent["answers"]] == INTERVIEW
    report = (tmp_path / "var" / "report.md").read_text(encoding="utf-8")
    assert "drafted **caddy-reverse-proxy**" in report
    assert "ripgrep" in report.split("## Rejected")[1]


def test_an_interruption_mid_plan_resumes_at_the_first_undecided_item(
    tmp_path: Path, seeded: Path, make_server  # noqa: F811
):
    with make_server(DocsHandler) as base:
        # Accept the first item, then walk away before deciding the second.
        first, said_first = make_scientist(tmp_path, seeded, base, [*INTERVIEW, "a"])
        assert first.run() == 130
        assert sum("accept / reject / skip" in q for q in said_first.asked) == 2

        second, said_second = make_scientist(tmp_path, seeded, base, ["r"])
        assert second.run() == 0

    # Only the undecided item came back; the accepted one was not re-asked.
    assert len(said_second.asked) == 1
    assert "[1/1] ripgrep" in said_second.output
    assert "caddy-reverse-proxy" not in said_second.output.split("[plan]")[1].split("[populate]")[0]
    report = (tmp_path / "var" / "report.md").read_text(encoding="utf-8")
    assert "drafted **caddy-reverse-proxy**" in report


def test_a_skipped_item_comes_back_next_run_and_a_rejected_one_does_not(
    tmp_path: Path, seeded: Path, make_server  # noqa: F811
):
    with make_server(DocsHandler) as base:
        first, _ = make_scientist(tmp_path, seeded, base, [*INTERVIEW, "s", "r"])
        assert first.run() == 0

        second, said = make_scientist(tmp_path, seeded, base, ["a"])
        second.session.phases.pop("plan")
        second.session.phases.pop("populate")
        second.session.phases.pop("report")
        assert second.run() == 0

    assert len(said.asked) == 1
    assert "caddy-reverse-proxy" in said.output
    assert "ripgrep" not in "\n".join(said.asked)


def test_an_accepted_skill_whose_docs_are_unreachable_is_reported_not_called_a_hand_install(
    tmp_path: Path, seeded: Path  # noqa: F811
):
    scientist, _ = make_scientist(tmp_path, seeded, "http://127.0.0.1:9", [*INTERVIEW, "a", "r"])
    assert scientist.run() == 0

    report = (tmp_path / "var" / "report.md").read_text(encoding="utf-8")
    assert "## Accepted but not drafted" in report
    assert "caddy-reverse-proxy" in report.split("## Accepted but not drafted")[1]
    assert "Nothing." in report.split("## Accepted — run these by hand")[1]
    populated = (tmp_path / "var" / "populate.md").read_text(encoding="utf-8")
    assert "http://127.0.0.1:9/caddy" in populated


def test_scan_only_runs_s0_and_s1_and_nothing_else(
    tmp_path: Path, seeded: Path, make_server  # noqa: F811
):
    with make_server(DocsHandler) as base:
        scientist, scripted = make_scientist(tmp_path, seeded, base, [])
        assert scientist.run(session.CHECKUP_PHASES) == 0

    written = {p.name for p in (tmp_path / "var").iterdir()}
    assert written == {"session.json", "inventory.json", "inventory.md", "gaps.json", "gaps.md"}
    # No question was asked, no plan built, nothing staged.
    assert scripted.asked == []
    assert not (seeded / "staged").exists()
    assert set(scientist.session.phases) == {"scan", "gaps"}
    assert "caddy-reverse-proxy" in (tmp_path / "var" / "gaps.md").read_text(encoding="utf-8")


def test_the_scan_only_flag_selects_exactly_those_phases():
    assert session.CHECKUP_PHASES == ("scan", "gaps")
    assert session.PHASES[:2] == session.CHECKUP_PHASES


def test_no_phase_writes_outside_the_paths_it_declares(
    tmp_path: Path, seeded: Path, make_server  # noqa: F811
):
    with make_server(DocsHandler) as base:
        scientist, _ = make_scientist(tmp_path, seeded, base, [*INTERVIEW, "a", "a"])
        assert scientist.run() == 0

        declared = {session.SESSION_FILE}
        for names in session.DECLARED_WRITES.values():
            declared |= set(names)
        assert {p.name for p in (tmp_path / "var").rglob("*")} == declared

        # The guard is enforcement, not documentation: a phase that strays raises.
        rogue = tmp_path / "var" / "rogue.txt"

        def stray() -> str:
            rogue.write_text("not declared", encoding="utf-8")
            return "wrote where it should not"

        with pytest.raises(session.ScientistError, match="rogue.txt"):
            scientist._guarded("scan", stray)


def test_the_populate_phase_may_write_the_library_staged_tree_and_nothing_else(
    tmp_path: Path, seeded: Path, make_server  # noqa: F811
):
    with make_server(DocsHandler) as base:
        scientist, _ = make_scientist(tmp_path, seeded, base, [*INTERVIEW, "a", "a"])
        assert scientist.run() == 0

        allowed = scientist._allowed("populate")
        assert seeded / "staged" in allowed
        assert seeded not in allowed

        def stray_active() -> str:
            (seeded / "smuggled" ).mkdir()
            (seeded / "smuggled" / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")
            return "activated something"

        with pytest.raises(session.ScientistError, match="smuggled"):
            scientist._guarded("populate", stray_active)


def test_a_skill_shaped_catalog_entry_carries_its_primary_docs_into_the_plan(tmp_path: Path):
    catalog = synthetic_catalog("http://docs.example")
    ranked = gaps.find_gaps({"entries": []}, catalog, limit=None)
    by_id = {g.id: g.to_dict() for g in ranked}

    assert by_id["skill:caddy-reverse-proxy"]["sources"] == [
        {"url": "http://docs.example/caddy", "taint": TAINT}
    ]
    # An entry with no docs gains no key at all — S1's existing shape is untouched.
    assert "sources" not in by_id["cli:ripgrep"]
