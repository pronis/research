"""Blueprint slot 5, Knowledge: index the Obsidian vault into KnowledgeStore.

Bulk indexing goes through OpenJarvis's own ``obsidian`` connector — no parser
of our own. Two rules ride the index, both enforced here in code rather than
left to a prompt:

- ``Data Mining/`` (the texting corpus, Spec 4) is never indexed by this path;
  its distillation into vault notes or episodes is a separate, deliberate step
  that produces the note this connector then sees, same as everything else.
- ``publish:`` frontmatter is carried into row metadata unread — it gates the
  loci (Quartz) site build, not what reaches the AI's index. Filtering ingest
  on it would make the connector a second, silent publish switch; the owner
  is the only one who is.

Rows carry provenance ``vault:<folder>`` (the vault-relative top-level
directory, or ``vault:`` for a root note) so retrieval can scope to a section
of the vault the same way :mod:`hai_research.kb` scopes to a research topic.
"""

from __future__ import annotations

from openjarvis.connectors.obsidian import ObsidianConnector
from openjarvis.connectors.store import KnowledgeStore

#: Vault-relative folders never indexed by this connector (Spec 4's rule).
DEFAULT_EXCLUDE = ("Data Mining",)

#: Config example for the connector wiring (Blueprint slot 5 "Default" line).
#: A real vault has more folders; only the excluded set is load-bearing here.
EXAMPLE_CONFIG = {
    "vault_path": "~/Documents/vault",
    "exclude": DEFAULT_EXCLUDE,
}


def folder_of(rel_path: str) -> str:
    """The vault-relative top-level folder of a ``doc_id``'s path, or ``""`` at the root."""
    head, sep, _ = rel_path.partition("/")
    return head if sep else ""


def _is_excluded(rel_path: str, exclude: tuple[str, ...]) -> bool:
    return any(rel_path == folder or rel_path.startswith(f"{folder}/") for folder in exclude)


def provenance(folder: str) -> str:
    return f"vault:{folder}"


def index_vault(
    store: KnowledgeStore,
    vault_path: str,
    *,
    exclude: tuple[str, ...] = DEFAULT_EXCLUDE,
) -> int:
    """Sync the vault through OpenJarvis's connector and store one row per note.

    ``publish`` (and every other frontmatter key) rides into ``metadata``
    unchanged and unread — nothing here branches on it.
    """
    connector = ObsidianConnector(vault_path)
    written = 0
    for doc in connector.sync():
        rel_path = doc.doc_id.removeprefix("obsidian:")
        if _is_excluded(rel_path, exclude):
            continue
        folder = folder_of(rel_path)
        store.store(
            doc.content,
            source=provenance(folder),
            source_id=doc.doc_id,
            doc_id=doc.doc_id,
            doc_type=doc.doc_type,
            title=doc.title,
            url=doc.url,
            timestamp=doc.timestamp,
            metadata=dict(doc.metadata),
        )
        written += 1
    return written
