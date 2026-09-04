"""The seed library: what installs is what the dispatcher can load, and every skill vets.

Spec 5 "Seeded, never cold" — the shipped set is checked here rather than trusted,
because a skill that fails the parser or the vetter on the owner's machine fails
after it has already been copied out of the repo.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from hai_research.skills import DECIDER_FILE, Library, validate_skill_md
from hai_research.vetter import vet

SEED = Path(__file__).resolve().parents[1] / "seed"
INSTALL = SEED / "install.sh"
SCRIPT_SUFFIXES = {".py", ".sh"}


def payload() -> set[str]:
    """Every file the install owes the destination, keyed as the destination sees it."""
    files = {DECIDER_FILE}
    files |= {
        str(p.relative_to(SEED / "skills"))
        for p in (SEED / "skills").rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"
    }
    files |= {
        str(p.relative_to(SEED)) for p in (SEED / "shelf").rglob("*") if p.is_file()
    }
    return files


def packages() -> list[Path]:
    return sorted(p for p in (SEED / "skills").iterdir() if (p / "SKILL.md").is_file())


def scripts_of(package: Path) -> dict[str, str]:
    return {
        str(p.relative_to(package)): p.read_text(encoding="utf-8")
        for p in sorted(package.rglob("*"))
        if p.is_file() and p.suffix in SCRIPT_SUFFIXES and "__pycache__" not in p.parts
    }


def install(dest: Path, *args: str) -> list[str]:
    done = subprocess.run(
        ["bash", str(INSTALL), "--dest", str(dest), *args],
        capture_output=True, text=True, check=True,
    )
    return done.stdout.split()


def test_dry_run_lists_exactly_what_it_would_copy(tmp_path: Path):
    dest = tmp_path / "agents"
    assert set(install(dest, "--dry-run")) == payload()
    assert not dest.exists()


def test_install_writes_the_library_the_dispatcher_loads(tmp_path: Path):
    dest = tmp_path / "agents"
    listed = install(dest)
    assert set(listed) == payload()
    assert {str(p.relative_to(dest)) for p in dest.rglob("*") if p.is_file()} == payload()

    library = Library.load(dest)
    assert {p.name for p in packages()} == set(library.active)
    # The shelf rides along without a SKILL.md, so the loader walks past it.
    assert (dest / "shelf" / "conductor.md").is_file()
    assert "shelf" not in library.active
    assert library.match("commit this work")[0].name == "commit-work"


def test_the_seed_is_not_cold(tmp_path: Path):
    """A curated set, the owner's own patterns, and the decider on top."""
    names = {p.name for p in packages()}
    assert len(names) >= 25
    assert {"verify-before-claim", "load-state-before-acting", "context-economy"} <= names
    assert (SEED / DECIDER_FILE).is_file()
    for page in ("conductor", "whisperx-rig", "claude-office", "propagate"):
        assert (SEED / "shelf" / f"{page}.md").is_file()


@pytest.mark.parametrize("package", packages(), ids=lambda p: p.name)
def test_every_seed_skill_parses_and_passes_the_vetter(package: Path):
    raw = (package / "SKILL.md").read_text(encoding="utf-8")
    manifest = validate_skill_md(raw)
    assert manifest.name == package.name
    vet(raw, scripts_of(package))
