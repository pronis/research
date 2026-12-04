"""Stage 4's library: seeded never cold, the decider on top, staged skills present but inert."""

from __future__ import annotations

from pathlib import Path

import pytest

from pronis_research.skills import (
    DECIDER_FILE,
    DECIDER_TOKEN_BUDGET,
    STAGED_DIR,
    Library,
    LibraryError,
    seed,
    skill_allowed_tools,
    skill_triggers,
    validate_skill_md,
)

DECIDER = "# Decider\n\nOne skill per task. Match on the task's words. Escalate before bluffing.\n"


def skill_md(name: str, description: str, *, body: str = "Do the thing.", **extra: str) -> str:
    front = "".join(f"{k}: {v}\n" for k, v in extra.items())
    return f"---\nname: {name}\ndescription: {description}\n{front}---\n\n{body}\n"


def write_skill(root: Path, name: str, description: str, **kw) -> Path:
    d = root / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(skill_md(name, description, **kw), encoding="utf-8")
    return d


@pytest.fixture
def seeded(tmp_path: Path) -> Path:
    """A synthetic seed shaped like the owner's curated set: three skills and a decider."""
    root = tmp_path / "skills"
    root.mkdir()
    (root / DECIDER_FILE).write_text(DECIDER, encoding="utf-8")
    write_skill(root, "commit-work", "Commit the current work with a conventional message",
                tags="[git, commit]", required_capabilities="[git_tool]")
    write_skill(root, "crafting-readmes", "Write or improve a README for a repository",
                model="local-large")
    write_skill(root, "review-diff", "Review a diff for bugs and over-engineering", tier="small")
    return root


def test_cold_library_refuses_to_load(tmp_path: Path):
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(LibraryError, match="cold"):
        Library.load(empty)
    (empty / DECIDER_FILE).write_text(DECIDER)
    with pytest.raises(LibraryError, match="no skill"):
        Library.load(empty)


def test_seeded_library_loads_skills_and_decider(seeded: Path):
    library = Library.load(seeded)
    assert set(library.active) == {"commit-work", "crafting-readmes", "review-diff"}
    assert library.decider == DECIDER
    assert library.active["commit-work"].required_capabilities == ["git_tool"]
    assert library.active["crafting-readmes"].model == "local-large"


def test_decider_over_budget_is_refused(seeded: Path):
    (seeded / DECIDER_FILE).write_text("reasoning " * DECIDER_TOKEN_BUDGET)
    with pytest.raises(LibraryError, match="budget"):
        Library.load(seeded)


def test_openjarvis_parser_rejects_bad_frontmatter():
    with pytest.raises(LibraryError, match="lowercase"):
        validate_skill_md(skill_md("Bad-Name", "x"))
    with pytest.raises(LibraryError, match="description"):
        validate_skill_md("---\nname: ok\n---\nbody\n")
    with pytest.raises(LibraryError, match="budget"):
        validate_skill_md(skill_md("ok", "x", body="word " * 4000))


def test_p2_extras_parse_as_typed_lists():
    raw = skill_md(
        "watch-inbox",
        "React when a new email lands",
        triggers='["senses.email.received"]',
        allowed_tools='["network:fetch"]',
        model="local-large",
    )
    manifest = validate_skill_md(raw)
    assert skill_triggers(manifest) == ["senses.email.received"]
    assert skill_allowed_tools(manifest) == ["network:fetch"]
    assert manifest.model == "local-large"


def test_p2_extras_default_empty_when_absent(seeded: Path):
    manifest = Library.load(seeded).active["commit-work"]
    assert skill_triggers(manifest) == []
    assert skill_allowed_tools(manifest) == []


def test_p2_extra_rejects_non_list_shape():
    raw = skill_md("bad-triggers", "x", triggers="not-a-list")
    manifest = validate_skill_md(raw)
    with pytest.raises(LibraryError, match="triggers"):
        skill_triggers(manifest)


def test_match_ranks_by_task_words_and_skips_unrelated(seeded: Path):
    library = Library.load(seeded)
    ranked = library.match("commit this work in git")
    assert ranked[0].name == "commit-work"
    assert "crafting-readmes" not in [m.name for m in ranked]
    assert library.match("") == []


def test_staged_skill_is_present_but_never_matched(seeded: Path):
    write_skill(seeded / STAGED_DIR, "deploy-site", "Deploy the site to the static host")
    library = Library.load(seeded)
    assert "deploy-site" in library.staged
    assert "deploy-site" not in library.active
    assert library.match("deploy the site") == []


def test_approve_is_the_only_way_a_staged_skill_activates(seeded: Path):
    write_skill(seeded / STAGED_DIR, "deploy-site", "Deploy the site to the static host")
    library = Library.load(seeded)
    with pytest.raises(LibraryError, match="no staged"):
        library.approve("nope")
    library.approve("deploy-site")
    assert library.match("deploy the site")[0].name == "deploy-site"
    assert (seeded / "deploy-site" / "SKILL.md").is_file()
    assert not (seeded / STAGED_DIR / "deploy-site").exists()
    assert Library.load(seeded).active.keys() >= {"deploy-site"}


def test_seed_copies_the_curated_set_and_writes_the_decider(tmp_path: Path, seeded: Path):
    library = seed(tmp_path / "lib", seeded, ["commit-work", "review-diff"], DECIDER)
    assert set(library.active) == {"commit-work", "review-diff"}
    assert (tmp_path / "lib" / DECIDER_FILE).read_text() == DECIDER
    with pytest.raises(LibraryError, match="not found"):
        seed(tmp_path / "lib2", seeded, ["missing"], DECIDER)
