#!/usr/bin/env python3
"""Convert the owner's curated ``~/.claude/skills`` into ``seed/skills/``.

Spec 5 "Seeded, never cold": the library starts from the owner's set, in the
agentskills.io shape OpenJarvis's parser reads. The source tree is read-only —
every conversion happens here, so re-running after the owner edits a skill is
the whole update path:

    python seed/import_curated.py

What it converts, all mechanically:

* frontmatter is reduced to the recognized schema (``skills.KNOWN_FRONTMATTER_FIELDS``)
  — anything else moves under ``metadata.curated`` rather than being dropped;
* ``required_capabilities`` is filled from what the package's scripts actually
  do, read with the vetter's own tool markers, so the declaration matches;
* a script with no ``# self-check:`` marker gets the one named in SELF_CHECKS —
  the vetter refuses a crystallized script that names no way to verify it;
* a SKILL.md over the token budget keeps the thin manual hand-written in
  ``seed/manuals/<name>.md`` and moves its body to ``reference.md`` beside it.

Derived skills (``seed/skills/*`` with no counterpart in the source) are never
touched: only imported directory names are rewritten.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pronis_research.skills import (  # noqa: E402
    KNOWN_FRONTMATTER_FIELDS,
    SKILL_TOKEN_BUDGET,
    approx_tokens,
    split_frontmatter,
    validate_skill_md,
)
from pronis_research.vetter import _TOOL_MARKERS, vet  # noqa: E402

SOURCE = Path("~/.claude/skills")
HERE = Path(__file__).resolve().parent
SCRIPT_SUFFIXES = {".py", ".sh"}
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".git")

# Frontmatter spellings the owner's set uses for a field the parser maps under
# another name. Renamed, never dropped.
RENAMES = {"disable-model-invocation": "disable_model_invocation"}

# What each script's own check is, in the owner's words where the script states
# one. A script that names no check rots silently (Spec 5, crystallize guard 1),
# so an entry here is required before the import will write the file.
SELF_CHECKS = {
    "session-handoff/scripts/create_handoff.py": (
        "validate_handoff.py on the file this wrote exits 0"
    ),
    "session-handoff/scripts/list_handoffs.py": (
        "run it on a project with a known handoff — that filename appears"
    ),
    "session-handoff/scripts/validate_handoff.py": (
        "run it on a handoff still holding a TODO — it must exit non-zero"
    ),
    "session-handoff/scripts/check_staleness.py": (
        "run it on a handoff older than HEAD — it must report the commits since"
    ),
    "session-handoff/evals/setup_test_env.py": (
        "--clean removes the tree it built; a re-run leaves no residue"
    ),
    "sync-conflicts/resolve.sh": "resolve.sh --selftest",
}


class ImportError_(Exception):
    """A source skill cannot be converted without a decision this script cannot make."""


def scripts_of(package: Path) -> dict[str, str]:
    """Every runnable file in a package, keyed by its path relative to the package."""
    return {
        str(p.relative_to(package)): p.read_text(encoding="utf-8")
        for p in sorted(package.rglob("*"))
        if p.is_file() and p.suffix in SCRIPT_SUFFIXES and "__pycache__" not in p.parts
    }


def capabilities_used(scripts: dict[str, str]) -> list[str]:
    """The vetter's own markers, read as a declaration instead of a violation."""
    used = {tool for tool, pattern in _TOOL_MARKERS.items() for t in scripts.values()
            if pattern.search(t)}
    return sorted(used)


def add_self_check(name: str, rel: str, text: str) -> str:
    check = SELF_CHECKS.get(f"{name}/{rel}")
    if check is None:
        raise ImportError_(f"{name}/{rel} has no self-check — add one to SELF_CHECKS")
    marker = f"# self-check: {check}\n"
    lines = text.splitlines(keepends=True)
    at = 1 if lines and lines[0].startswith("#!") else 0
    return "".join(lines[:at]) + marker + "".join(lines[at:])


def normalise_frontmatter(front: dict, *, name: str, capabilities: list[str]) -> dict:
    out: dict = {}
    curated: dict = {}
    for key, value in front.items():
        key = RENAMES.get(key, key)
        if key in KNOWN_FRONTMATTER_FIELDS:
            out[key] = value
        else:
            curated[key] = value
    out["name"] = name
    if "description" not in out:
        raise ImportError_(f"{name}: no description in frontmatter")
    if capabilities:
        declared = set(out.get("required_capabilities") or ())
        out["required_capabilities"] = sorted(declared | set(capabilities))
    if curated:
        metadata = dict(out.get("metadata") or {})
        metadata["curated"] = curated
        out["metadata"] = metadata
    ordered = ["name", "description"]
    return {k: out[k] for k in ordered + [k for k in out if k not in ordered]}


def render(front: dict, body: str) -> str:
    dumped = yaml.safe_dump(front, sort_keys=False, allow_unicode=True, width=100).rstrip()
    return f"---\n{dumped}\n---\n\n{body.lstrip()}"


def convert(package: Path, dst: Path, name: str) -> list[str]:
    """Write the converted package under ``dst``; return one line per note worth reading."""
    notes: list[str] = []
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(package, dst, ignore=IGNORE)

    scripts = scripts_of(dst)
    for rel, text in list(scripts.items()):
        if "# self-check:" in text or "// self-check:" in text:
            continue
        scripts[rel] = add_self_check(name, rel, text)
        (dst / rel).write_text(scripts[rel], encoding="utf-8")
        notes.append(f"{name}: self-check marker added to {rel}")

    front, body = split_frontmatter((package / "SKILL.md").read_text(encoding="utf-8"))
    front = normalise_frontmatter(front, name=name, capabilities=capabilities_used(scripts))

    raw = render(front, body)
    if approx_tokens(raw) > SKILL_TOKEN_BUDGET:
        manual = HERE / "manuals" / f"{name}.md"
        if not manual.is_file():
            raise ImportError_(
                f"{name}: ~{approx_tokens(raw)} tokens over the {SKILL_TOKEN_BUDGET} budget "
                f"and no thin manual at {manual}"
            )
        (dst / "reference.md").write_text(body.lstrip(), encoding="utf-8")
        raw = render(front, manual.read_text(encoding="utf-8"))
        notes.append(f"{name}: body moved to reference.md, thin manual from manuals/{name}.md")

    (dst / "SKILL.md").write_text(raw, encoding="utf-8")
    validate_skill_md(raw)
    vet(raw, scripts_of(dst))
    return notes


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--dest", type=Path, default=HERE / "skills")
    args = parser.parse_args()

    source, dest = args.source.expanduser(), args.dest.expanduser()
    dest.mkdir(parents=True, exist_ok=True)
    imported, skipped, notes = [], [], []
    for child in sorted(source.iterdir()):
        if not (child / "SKILL.md").is_file():
            skipped.append(f"{child.name}: no readable SKILL.md (broken symlink?)")
            continue
        notes += convert(child, dest / child.name, child.name)
        imported.append(child.name)

    print(f"imported {len(imported)} skills into {dest}")
    for line in notes + [f"skipped {s}" for s in skipped]:
        print(f"  {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
