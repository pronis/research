"""Talk's quick look into the private vault: names without approval, one note with it."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from openjarvis.core.registry import ToolRegistry

from hai_research import vault
from hai_research.plugin import VaultFindTool, VaultReadTool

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
    found = VaultFindTool(root).execute(query="ingram")
    assert found.success and "- Work/Company/Cloud plan.md" in found.content
    read = VaultReadTool(root).execute(path="Work/Company/Cloud plan.md")
    assert read.success and "pricing" in read.content
    assert VaultReadTool(root).execute(path="x.md", start="soon").success is False
