"""Talk's quick look into the private vault: names without approval, one note with it."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from openjarvis.core.registry import ToolRegistry
from openjarvis.security.taint import TaintLabel

from research import local, vault
from research.plugin import VaultFindTool, VaultReadTool

SECRET = "raw-export-line"


def note(root: Path, rel: str, text: str, day: int = 1) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    stamp = 1_699_963_200 + day * 86_400  # noon UTC: the same date in any zone near it
    os.utime(path, (stamp, stamp))
    return path


@pytest.fixture
def root(tmp_path: Path) -> Path:
    vault_root = tmp_path / "private"
    note(vault_root, "Vault Map.md", "Journal lives in Daily Journal.")
    note(vault_root, "Daily Journal/2026-11-10.md", "progress on the launch", day=10)
    note(vault_root, "Daily Journal/2026-11-11.md", "quiet day", day=11)
    note(vault_root, "Work/Company/Cloud plan.md", "pricing and launch steps", day=5)
    note(vault_root, "Data Mining/journal export.md", SECRET, day=12)
    note(vault_root, ".obsidian/journal.md", SECRET, day=12)
    outside = note(tmp_path, "elsewhere/journal leak.md", SECRET)
    (vault_root / "Daily Journal" / "journal link.md").symlink_to(outside)
    return vault_root


def test_the_overview_is_the_map_and_the_folders_with_counts(root: Path) -> None:
    text = vault.find(root)
    assert "Journal lives in Daily Journal." in text
    assert "- Daily Journal/: 2 notes" in text and "- Work/: 1 notes" in text
    assert "Data Mining" not in text and ".obsidian" not in text


def test_the_overview_says_what_each_folder_holds_from_its_own_note(root: Path) -> None:
    note(root, "Prospects/Prospects.md",
         '---\npublish: false\ndescription: "Events found each week, in Events/."\n---\nbody text')
    note(root, "Prospects/Events/Events found 2026-12-14.md", "| table |")
    note(root, "Work/Work.md", "---\ndescription: [not, a, string]\n---\n")
    note(root, "Daily Journal/Daily Journal.md", "---\ndescription: " + "x" * 500 + "\n---\n")
    text = vault.find(root)
    prospects = "- Prospects/: 2 notes; folders inside: Events. Events found each week, in Events/."
    assert prospects in text
    assert "body text" not in text and "| table |" not in text
    # A description that is not text is left out.
    assert "- Work/: 2 notes; folders inside: Company\n" in text
    journal = next(line for line in text.splitlines() if line.startswith("- Daily Journal/"))
    assert len(journal) < vault.FOLDER_NOTE_CHARS + 40 and journal.endswith("…")


def test_a_folder_that_cannot_be_listed_still_gives_the_overview(root: Path) -> None:
    locked = root / "Locked"
    locked.mkdir()
    locked.chmod(0)
    try:
        text = vault.find(root)
    finally:
        locked.chmod(0o755)
    assert "- Locked/: 0 notes\n" in text and "- Work/: 1 notes" in text


def test_a_broken_folder_note_header_still_gives_the_overview(root: Path) -> None:
    note(root, "Work/Work.md", "---\ndescription: [unclosed\n")
    assert "- Work/: 2 notes; folders inside: Company\n" in vault.find(root)


def test_a_name_search_lists_names_best_match_then_newest_never_a_skipped_one(root: Path) -> None:
    text = vault.find(root, "journal")
    lines = [line for line in text.splitlines() if line.startswith("- ")]
    assert lines == [
        "- Daily Journal/2026-11-11.md · last changed 2023-11-25",
        "- Daily Journal/2026-11-10.md · last changed 2023-11-24",
    ]
    assert SECRET not in text and "leak" not in text and "export" not in text


def test_a_folder_lists_its_notes_newest_first(root: Path) -> None:
    text = vault.find(root, folder="Daily Journal", limit=1)
    assert "- Daily Journal/2026-11-11.md" in text and "2026-11-10" not in text
    assert "1 more not shown" in text


def test_a_search_inside_gives_names_and_none_of_the_text(root: Path) -> None:
    text = vault.find(root, "launch", inside=True)
    assert [line.split(" · ")[0] for line in text.splitlines() if line.startswith("- ")] == [
        "- Daily Journal/2026-11-10.md", "- Work/Company/Cloud plan.md"]
    assert "progress" not in text and "pricing" not in text


def test_nothing_found_says_it_is_not_proof_and_names_the_deeper_search(root: Path) -> None:
    text = vault.find(root, "zeppelin")
    assert "does not mean the vault lacks it" in text and "research_private" in text


@pytest.mark.parametrize("folder", ["Data Mining", "../elsewhere", ".obsidian"])
def test_a_folder_outside_or_skipped_is_refused(root: Path, folder: str) -> None:
    assert vault.find(root, "journal", folder=folder).startswith("No folder")


@pytest.mark.parametrize("front, told", [
    ("updated: 2023-10-30", "updated 2023-10-30 by its own date (file saved 2023-11-25, "),
    ("updated: 2023-11-25", "· last changed 2023-11-25 ·"),
    ("updated: soon", "· last changed 2023-11-25 ·"),
    ("status: [unclosed", "· last changed 2023-11-25 ·"),
    ("- a list", "· last changed 2023-11-25 ·"),
    ("status: draft", "· last changed 2023-11-25 ·"),
])
def test_a_note_read_is_dated_by_what_it_says_not_by_the_sync(
    root: Path, front: str, told: str
) -> None:
    note(root, "Work/plan.md", f"---\n{front}\n---\nsteps", day=11)
    assert told in vault.read(root, "Work/plan.md")[1].splitlines()[0]


def test_a_note_is_read_in_parts(root: Path) -> None:
    ok, text = vault.read(root, "Work/Company/Cloud plan.md", max_chars=7)
    assert ok and "pricing" in text and "call vault_read with start=7" in text
    ok, text = vault.read(root, "Work/Company/Cloud plan.md", start=7)
    assert ok and " and launch steps" in text and "(End of the note.)" in text


@pytest.mark.parametrize("path", [
    "Data Mining/journal export.md", ".obsidian/journal.md", "Daily Journal/journal link.md",
    "../elsewhere/journal leak.md", "Daily Journal", "",
])
def test_a_note_never_read_is_refused_without_its_text(root: Path, path: str) -> None:
    ok, text = vault.read(root, path)
    assert not ok and SECRET not in text


def test_a_box_without_a_vault_says_so(tmp_path: Path) -> None:
    assert vault.find(tmp_path / "none").startswith("No private vault on this box")
    assert vault.read(tmp_path / "none", "a.md")[0] is False


def test_the_tools_are_registered_and_only_reading_asks_first(root: Path) -> None:
    assert ToolRegistry.get("vault_find") is VaultFindTool
    assert ToolRegistry.get("vault_read") is VaultReadTool
    assert VaultFindTool().spec.requires_confirmation is False
    assert VaultReadTool().spec.requires_confirmation is True
    found = VaultFindTool(root).execute(query="cloud plan")
    assert found.success and "- Work/Company/Cloud plan.md" in found.content
    read = VaultReadTool(root).execute(path="Work/Company/Cloud plan.md")
    assert read.success and "pricing" in read.content
    assert VaultReadTool(root).execute(path="x.md", start="soon").success is False


# -- the owner's vaults ------------------------------------------------------


@pytest.fixture
def team(tmp_path: Path, root: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    team_root = tmp_path / "team"
    note(team_root, "Meetings/kickoff.md", "agenda")
    listing = tmp_path / "vaults.toml"
    listing.write_text(f'[vaults]\nteam = "{team_root}"\n')
    monkeypatch.setenv("PRONIS_RESEARCH_VAULT", str(root))
    monkeypatch.setenv("PRONIS_VAULTS_FILE", str(listing))
    return team_root


def test_with_no_list_the_private_vault_is_the_only_one(
    tmp_path: Path, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PRONIS_RESEARCH_VAULT", str(root))
    monkeypatch.setenv("PRONIS_VAULTS_FILE", str(tmp_path / "absent.toml"))
    assert local.vaults() == {"private": root}
    assert "vaults:" not in VaultFindTool().spec.description


def test_the_list_adds_the_team_vault_and_the_description_names_both(
    root: Path, team: Path
) -> None:
    assert local.vaults() == {"private": root, "team": team}
    for tool in (VaultFindTool(), VaultReadTool()):
        assert "The owner's vaults: private, team" in tool.spec.description


def test_a_team_search_finds_the_team_note_and_not_the_private_ones(team: Path) -> None:
    text = VaultFindTool().execute(query="kickoff", vault="team").content
    assert "- Meetings/kickoff.md" in text
    assert "journal" not in VaultFindTool().execute(query="journal", vault="team").content.lower()
    assert "Meetings" not in VaultFindTool().execute(query="kickoff").content


def test_an_unknown_vault_is_refused_naming_the_vaults(team: Path) -> None:
    result = VaultReadTool().execute(path="x.md", vault="work")
    assert result.success is False
    assert result.content == "No vault named 'work'. The owner's vaults: private, team."


def test_a_team_vault_missing_from_this_box_is_refused(team: Path) -> None:
    team.rename(team.with_name("moved"))
    result = VaultFindTool().execute(vault="team")
    assert result.success is False and "not on this box" in result.content


@pytest.mark.parametrize("text", ["[vaults\nteam = ", 'vaults = "~/notes"\n'])
def test_a_list_that_cannot_be_read_refuses_and_never_crashes(
    team: Path, tmp_path: Path, text: str
) -> None:
    (tmp_path / "vaults.toml").write_text(text)
    for tool in (VaultFindTool(), VaultReadTool()):
        assert "cannot be read" in tool.spec.description
        result = tool.execute(path="x.md")
        assert result.success is False and "cannot be read" in result.content


def test_a_read_note_marks_the_talk_secret() -> None:
    assert TaintLabel.SECRET in VaultReadTool.output_taint
    assert not getattr(VaultFindTool, "output_taint", frozenset())


# -- an agent pinned to vaults (a room bot) -----------------------------------


@pytest.fixture
def pinned(team: Path, tmp_path: Path):
    from openjarvis.security import talk_scope

    talk_scope.begin_agent({"private": True, "asker": "bot", "vaults": ["team"]})
    yield tmp_path / "vaults.toml"
    talk_scope.begin_agent({})


def test_a_pinned_agent_reads_its_vault_by_default_and_never_the_private_one(pinned: Path) -> None:
    assert "- Meetings/kickoff.md" in VaultFindTool().execute(query="kickoff").content
    for tool in (VaultFindTool(), VaultReadTool()):
        result = tool.execute(path="Daily Journal/2026-11-10.md", vault="private")
        assert result.success is False
        assert result.content == "This assistant may only look in: team."


def test_a_pinned_read_skips_the_card_only_when_the_owner_lists_the_vault_cardless(
    pinned: Path,
) -> None:
    read = VaultReadTool()
    assert read.skips_card({"path": "Meetings/kickoff.md"}) is False  # not listed yet
    listing = pinned.read_text()
    pinned.write_text('cardless = ["team", "private"]\n' + listing)
    assert local.cardless() == frozenset({"team"})
    assert read.skips_card({"path": "Meetings/kickoff.md"}) is True
    assert read.skips_card({"path": "x.md", "vault": "private"}) is False


def test_an_unpinned_agent_never_skips_the_card(team: Path, tmp_path: Path) -> None:
    from openjarvis.security import talk_scope

    (tmp_path / "vaults.toml").write_text('cardless = ["team"]\n[vaults]\nteam = "x"\n')
    talk_scope.begin_agent({"private": True, "asker": "someone"})
    assert VaultReadTool().skips_card({"path": "a.md", "vault": "team"}) is False


def test_a_broken_cardless_list_skips_no_card(pinned: Path) -> None:
    pinned.write_text('cardless = "team"\n' + pinned.read_text())
    assert VaultReadTool().skips_card({"path": "a.md"}) is False


def test_the_local_vault_root_is_read_from_the_box_config(tmp_path, monkeypatch):
    # pronis D.179: the vault path is never named in a tracked file.
    from research import local
    cfg = tmp_path / "vaults.toml"
    cfg.write_text('private = "/srv/notes"\n')
    monkeypatch.delenv("PRONIS_RESEARCH_VAULT", raising=False)
    monkeypatch.delenv("PRONIS_RESEARCH_VAULT", raising=False)
    monkeypatch.setenv("PRONIS_VAULTS_FILE", str(cfg))
    assert str(local._vault_root()) == "/srv/notes"
    monkeypatch.setenv("PRONIS_VAULTS_FILE", str(tmp_path / "none.toml"))
    assert str(local._vault_root()).endswith("/Documents/vault")
