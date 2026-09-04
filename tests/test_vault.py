"""Vault → KnowledgeStore: exclusion, publish as inert metadata, provenance.

The fixture is a synthetic vault this test builds and tears down — never a
real one (hai-os RULES.md: the real vault's first run is the owner's, from a
runbook, not a task).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from openjarvis.connectors.store import KnowledgeStore

from hai_research.vault import EXAMPLE_CONFIG, folder_of, index_vault, provenance


def _write(vault: Path, rel_path: str, body: str, *, frontmatter: str = "") -> None:
    path = vault / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    text = f"---\n{frontmatter}\n---\n{body}" if frontmatter else body
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def fake_vault(tmp_path: Path) -> Path:
    vault = tmp_path / "vault"
    _write(vault, "Projects/hai-os.md", "Composition root notes.", frontmatter="publish: true")
    _write(vault, "Journal/2026-09-04.md", "Private journal entry.", frontmatter="publish: false")
    _write(vault, "Data Mining/corpus/whatsapp/thread-1.md", "Raw export text, never indexed.")
    _write(vault, "root-note.md", "A note with no subfolder.")
    return vault


@pytest.fixture
def store():
    with KnowledgeStore(":memory:") as s:
        yield s


def test_data_mining_is_never_indexed(fake_vault, store):
    index_vault(store, str(fake_vault))
    assert store.retrieve("export", top_k=10) == []
    assert store.count() == 3  # every note except the excluded Data Mining one


def test_publish_frontmatter_rides_as_metadata_never_a_filter(fake_vault, store):
    index_vault(store, str(fake_vault))
    published = store.retrieve("Composition", top_k=10, source=provenance("Projects"))
    unpublished = store.retrieve("journal", top_k=10, source=provenance("Journal"))
    # Both the published and the unpublished note are indexed — publish never gates ingest.
    assert published[0].metadata.get("publish") == "true"
    assert unpublished[0].metadata.get("publish") == "false"


def test_provenance_is_vault_folder_on_every_row(fake_vault, store):
    index_vault(store, str(fake_vault))
    projects = store.retrieve("Composition", top_k=10, source=provenance("Projects"))
    journal = store.retrieve("journal", top_k=10, source=provenance("Journal"))
    root = store.retrieve("subfolder", top_k=10, source=provenance(""))
    assert projects[0].metadata["title"] == "hai-os"
    assert journal[0].metadata["title"] == "2026-09-04"
    assert root[0].metadata["title"] == "root-note"


def test_folder_of_root_note_is_empty_string():
    assert folder_of("root-note.md") == ""
    assert folder_of("Projects/hai-os.md") == "Projects"


def test_example_config_excludes_data_mining():
    assert "Data Mining" in EXAMPLE_CONFIG["exclude"]
