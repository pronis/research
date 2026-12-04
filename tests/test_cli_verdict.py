"""`hai-research verdict`: the capability verdict over the CLI, for hai-os's dispatcher."""

from __future__ import annotations

import json
from pathlib import Path

from pronis_research.cli import main
from tests.test_skills import seeded  # noqa: F401

DIFF_TASK = "Review a diff for bugs and over-engineering"
CADDY_TASK = "configure a caddy reverse proxy"


def run(capsys, seeded: Path, tmp_path: Path, *argv: str) -> dict:  # noqa: F811
    rc = main(
        ["verdict", "--skills", str(seeded), "--audit", str(tmp_path / "verdicts.jsonl"),
         "--wiki", str(tmp_path / "wiki"), *argv]
    )
    assert rc == 0
    return json.loads(capsys.readouterr().out)


def test_can_names_the_skill_with_its_body_path_and_binding(capsys, seeded, tmp_path):  # noqa: F811
    out = run(capsys, seeded, tmp_path, "--task", DIFF_TASK)
    assert out["verdict"] == "can"
    assert out["skill"] == "review-diff"
    assert out["score"] == 1.0
    assert out["path"] == str(seeded / "review-diff" / "SKILL.md")
    assert out["body"].strip() == "Do the thing."
    assert out["required_capabilities"] == []
    assert out["tier"] == "small" and out["model"] == ""
    assert out["observables"][0] == "skill=review-diff score=1.00 threshold=0.25"
    assert out["annotations"] == {}


def test_can_carries_required_capabilities_and_needs_the_allowed_tool(capsys, seeded, tmp_path):  # noqa: F811
    task = "commit this work in git"
    out = run(capsys, seeded, tmp_path, "--task", task, "--allowed-tool", "git_tool")
    assert (out["verdict"], out["skill"]) == ("can", "commit-work")
    assert out["required_capabilities"] == ["git_tool"]
    out = run(capsys, seeded, tmp_path, "--task", task)
    assert out["verdict"] == "escalate"
    assert out["tools_missing"] == ["git_tool"]


def test_learn_first_when_docs_are_supplied(capsys, seeded, tmp_path):  # noqa: F811
    out = run(capsys, seeded, tmp_path, "--task", CADDY_TASK, "--doc", "http://docs.test/caddy")
    assert out["verdict"] == "learn-first"
    assert out["skill"] is None and "path" not in out
    assert out["docs_supplied"] is True


def test_escalate_with_no_skill_no_docs_no_wiki(capsys, seeded, tmp_path):  # noqa: F811
    out = run(capsys, seeded, tmp_path, "--task", CADDY_TASK)
    assert out["verdict"] == "escalate"
    assert out["observables"][-2:] == ["wiki_rows=0", "docs_supplied=False"]


def test_exclude_drops_the_failed_skill(capsys, seeded, tmp_path):  # noqa: F811
    out = run(capsys, seeded, tmp_path, "--task", DIFF_TASK, "--exclude", "review-diff")
    assert out["verdict"] == "escalate" and out["skill"] is None


def test_every_verdict_is_appended_to_the_audit_file(capsys, seeded, tmp_path):  # noqa: F811
    run(capsys, seeded, tmp_path, "--task", DIFF_TASK)
    run(capsys, seeded, tmp_path, "--task", CADDY_TASK)
    rows = [json.loads(x) for x in (tmp_path / "verdicts.jsonl").read_text().splitlines()]
    assert [r["verdict"] for r in rows] == ["can", "escalate"]


def test_a_missing_library_is_an_error_json(capsys, tmp_path):
    rc = main(["verdict", "--task", "x", "--skills", str(tmp_path / "none"),
               "--audit", str(tmp_path / "a.jsonl"), "--wiki", str(tmp_path / "wiki")])
    assert rc == 1
    assert "no skill library" in json.loads(capsys.readouterr().out)["error"]
