"""S1: what the reference setup carries that this machine does not, ranked on observables."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pronis_research.scientist import gaps

SEED = Path(__file__).resolve().parents[1] / "seed"


# --- a synthetic reference catalog ---------------------------------------------


def generated(**over) -> dict:
    entry = {
        "kind": "cli",
        "name": "rg",
        "description": "",
        "languages": [],
        "config_markers": ["rg"],
        "install": "apt install ripgrep",
        "undo": "apt remove ripgrep",
        "setups": ["alex"],
    }
    entry.update(over)
    return entry


def write_catalog(tmp_path: Path, entries: list[dict], notes: dict[str, str] | None = None):
    catalog_dir = tmp_path / "catalog"
    catalog_dir.mkdir(parents=True)
    (catalog_dir / "catalog.json").write_text(
        json.dumps({"setups": ["alex"], "entries": entries}), encoding="utf-8"
    )
    notes_dir = tmp_path / "catalog-notes"
    notes_dir.mkdir(parents=True)
    for name, text in (notes or {}).items():
        (notes_dir / name).write_text(text, encoding="utf-8")
    return gaps.load_catalog(catalog_dir / "catalog.json", notes_dir)


def inventory(*entries: dict) -> dict:
    return {"generated_at": "2026-09-06T00:00:00+00:00", "entries": list(entries)}


def have(kind: str, name: str, **detail) -> dict:
    return {"kind": kind, "name": name, "source": "test", "detail": detail, "used": "unknown"}


def repo(name: str, language: str) -> dict:
    return have("git_repo", name, primary_language=language, last_commit=None)


def project(path: str, *, allowed_tools: list[str] = (), mcp_servers: list[str] = ()) -> dict:
    return have(
        "claude_project",
        path,
        mcp_servers=list(mcp_servers),
        enabled_mcpjson_servers=[],
        allowed_tools=list(allowed_tools),
    )


# --- the four contracted behaviours --------------------------------------------


def test_inventory_missing_one_catalog_entry_surfaces_exactly_that_gap(tmp_path: Path):
    catalog = write_catalog(
        tmp_path,
        [
            generated(name="rg"),
            generated(name="jq", config_markers=["jq"]),
            generated(kind="skill", name="research", config_markers=["research"]),
        ],
    )

    found = gaps.find_gaps(
        inventory(have("cli", "rg"), have("skill", "research")), catalog
    )

    assert [g.id for g in found] == ["cli:jq"]
    assert found[0].install and found[0].undo


def test_empty_inventory_yields_a_capped_starting_set_ordered_by_load_bearing(tmp_path: Path):
    entries = [generated(name=f"tool{i:02d}", config_markers=[f"tool{i:02d}"]) for i in range(40)]
    notes = {
        "cli-tool30.md": "---\nentry: cli:tool30\nload_bearing: 5\n---\n\nLoad-bearing.\n",
        "cli-tool31.md": "---\nentry: cli:tool31\nload_bearing: 3\n---\n\nUseful.\n",
    }
    catalog = write_catalog(tmp_path, entries, notes)

    found = gaps.find_gaps(inventory(), catalog, limit=5)

    assert len(found) == 5
    # Nothing is known about the user yet, so only the curated rank separates them.
    assert [g.id for g in found[:2]] == ["cli:tool30", "cli:tool31"]
    assert [g.score for g in found] == sorted((g.score for g in found), reverse=True)
    # The remainder tie at the floor and fall back to a stable id order.
    assert [g.id for g in found[2:]] == ["cli:tool00", "cli:tool01", "cli:tool02"]


def test_inventory_that_already_has_everything_yields_no_gaps(tmp_path: Path):
    catalog = write_catalog(
        tmp_path,
        [
            generated(name="rg"),
            generated(kind="plugin", name="ponytail", config_markers=["ponytail"]),
            generated(kind="mcp_server", name="playwright", config_markers=["playwright"]),
        ],
        {
            "method-queue.md": (
                "---\nkind: method\nname: queue\ndetect: [conductor]\n"
                'install: "run a gated queue"\nundo: "stop running it"\n---\n\nWhy.\n'
            )
        },
    )

    found = gaps.find_gaps(
        inventory(
            have("cli", "rg"),
            have("plugin", "ponytail"),
            have("mcp_server", "playwright"),
            have("cli", "conductor"),
        ),
        catalog,
    )

    assert found == []


def test_ranking_is_deterministic_for_the_same_inputs(tmp_path: Path):
    catalog = write_catalog(
        tmp_path,
        [generated(name=f"tool{i:02d}", config_markers=[f"tool{i:02d}"]) for i in range(20)],
        {"cli-tool07.md": "---\nentry: cli:tool07\nload_bearing: 4\n---\n\nMatters.\n"},
    )
    record = inventory(repo("a", "Python"), project("/p", allowed_tools=["tool03"]))

    runs = [
        [(g.id, g.score, g.observables) for g in gaps.find_gaps(record, catalog)] for _ in range(3)
    ]

    assert runs[0] == runs[1] == runs[2]


# --- the observables the rank is built from ------------------------------------


def test_repo_language_and_half_referencing_config_lift_a_gap(tmp_path: Path):
    catalog = write_catalog(
        tmp_path,
        [
            generated(kind="plugin", name="pyright-lsp", languages=["Python"],
                      config_markers=["pyright-lsp"]),
            generated(kind="plugin", name="lua-lsp", languages=["Lua"],
                      config_markers=["lua-lsp"]),
        ],
    )
    record = inventory(
        repo("hai-research", "Python"),
        repo("hai-surface", "Python"),
        project("/p", allowed_tools=["mcp__pyright-lsp__hover"]),
    )

    found = gaps.find_gaps(record, catalog)

    assert [g.id for g in found] == ["plugin:pyright-lsp", "plugin:lua-lsp"]
    assert "repos_in_language=2/2 (Python)" in found[0].observables
    assert "config_references=1/1" in found[0].observables
    assert "repos_in_language=0/2 (Lua)" in found[1].observables


def test_a_model_opinion_is_an_annotation_no_branch_reads(tmp_path: Path):
    note = (
        "---\nentry: cli:rg\nload_bearing: 2\nopinion: the single most important tool\n"
        "---\n\nSearch is the cheapest way to find code.\n"
    )
    catalog = write_catalog(tmp_path, [generated(name="rg")], {"cli-rg.md": note})
    plain = write_catalog(
        tmp_path / "plain",
        [generated(name="rg")],
        {"cli-rg.md": "---\nentry: cli:rg\nload_bearing: 2\n---\n\nSearch is cheap.\n"},
    )

    with_opinion = gaps.find_gaps(inventory(), catalog)[0]
    without = gaps.find_gaps(inventory(), plain)[0]

    assert with_opinion.entry.annotations == {"opinion": "the single most important tool"}
    assert with_opinion.score == without.score
    assert with_opinion.observables == without.observables


def test_a_note_declares_an_entry_no_scan_can_see(tmp_path: Path):
    catalog = write_catalog(
        tmp_path,
        [generated(name="rg")],
        {
            "method-queue.md": (
                "---\nkind: method\nname: unattended-agent-queue\nload_bearing: 5\n"
                'install: "keep a queue file, gate each task"\nundo: "stop running the queue"\n'
                "---\n\nAgent time is only useful unattended if a failure cannot make it worse.\n"
            )
        },
    )

    found = gaps.find_gaps(inventory(have("cli", "rg")), catalog)

    assert [g.id for g in found] == ["method:unattended-agent-queue"]
    assert found[0].entry.why.startswith("Agent time")
    assert "keep a queue file" in found[0].install


def test_an_entry_with_no_reversible_step_is_refused(tmp_path: Path):
    with pytest.raises(gaps.CatalogError, match="reversible install step"):
        write_catalog(tmp_path, [generated(name="rg", undo="")])


def test_a_note_naming_no_entry_is_refused(tmp_path: Path):
    with pytest.raises(gaps.CatalogError, match="names no entry"):
        write_catalog(tmp_path, [], {"stray.md": "---\nload_bearing: 3\n---\n\nWhy.\n"})


# --- the committed reference catalog -------------------------------------------


def test_the_shipped_catalog_loads_and_every_entry_is_reversible():
    catalog = gaps.load_catalog()

    assert catalog.setups and catalog.entries
    assert all(e.install and e.undo and e.setups for e in catalog.entries)
    assert {e.kind for e in catalog.entries} <= set(gaps._PRESENCE_KINDS)
    # The hand-written tier lives outside the tree the exporter wipes.
    assert not (SEED / "catalog" / "catalog-notes").exists()
    assert any(e.kind == "method" for e in catalog.entries), "notes declare what no scan sees"


def test_the_shipped_catalog_ranks_a_stranger_into_a_capped_starting_set():
    found = gaps.find_gaps(inventory(), gaps.load_catalog())

    assert len(found) == gaps.DEFAULT_LIMIT
    assert [g.score for g in found] == sorted((g.score for g in found), reverse=True)
    assert gaps.render_markdown(found, total=99).startswith("# Gaps")
