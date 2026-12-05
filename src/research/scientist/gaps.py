"""S1: what a setup like this usually has, that this machine does not.

Takes an S0 inventory record plus the repos it found and ranks what is missing
and why. The reference for "usually has" is v1's only one — the owner's own
setup, exported by ``seed/export_catalog.py`` — which is both the "help people
get close to what I have" ask and the reason this module is testable the day it
lands instead of waiting on a live source.

Two tiers, the shape ``seed/import_curated.py`` uses and the lesson it teaches
(its ``convert`` deletes the destination on every run): ``seed/catalog/`` is
regenerated wholesale and nothing hand-written may live there, while
``seed/catalog-notes/*.md`` sits outside that tree, is never regenerated, and
carries why an entry matters, how load-bearing it is, and the install step the
exporter cannot derive. A note may also declare an entry no scan can see
(``kind: method``).

Ranking is on observables only, ``verdict.py``'s rule: how many of the user's
repos are in a language the entry serves, whether a project config already
half-references it, how many reference setups carry it, and the curated
load-bearing rank. A model's opinion rides in ``annotations`` and no branch
reads it.

An empty inventory is a stranger's machine, where the whole catalog is a gap.
Emitting all of it undifferentiated helps nobody, so the output is capped and
the ranking degrades to the ordered starting set: with no repos and no configs
to weigh, only load-bearing rank and setup count remain.

``find_gaps``'s optional ``usage`` argument is the fifth observable, and the
only one that comes from this user's own history rather than his current
inventory: ``adoption.usage_observable`` turns "did he ever touch what he
adopted" into a signed nudge per catalog id, so an entry he adopted and never
used ranks below one he kept using if it ever resurfaces as a gap. Omitted,
ranking is exactly what it was before this existed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pronis_research.skills import split_frontmatter
from pronis_research.taint import TAINT

SEED = Path(__file__).resolve().parents[3] / "seed"
CATALOG_FILE = SEED / "catalog" / "catalog.json"
NOTES_DIR = SEED / "catalog-notes"

# A stranger's machine makes every entry a gap; this is how many are worth
# handing over as a starting set.
DEFAULT_LIMIT = 12

# The curated rank is 1-5; anything outside is a note to fix, not a score to use.
MIN_LOAD_BEARING = 1
MAX_LOAD_BEARING = 5

# What an inventory entry must be for a catalog entry of this kind to count as
# already present. A method is not installed as anything in particular, so its
# aliases are matched against every kind.
_PRESENCE_KINDS: dict[str, tuple[str, ...]] = {
    "skill": ("skill",),
    "plugin": ("plugin",),
    "mcp_server": ("mcp_server",),
    "cli": ("cli", "npm_package", "bun_package"),
    "method": (),
}

# Weights over the four observables. Load-bearing rank leads because it is the
# only one that still says anything on an empty inventory.
_W_LOAD_BEARING = 2.0
_W_SETUPS = 1.5
_W_CONFIG = 1.0
_W_REPOS = 0.5
_CONFIG_CAP = 4
_REPOS_CAP = 6


class CatalogError(Exception):
    """The reference catalog cannot be read as written."""


@dataclass(frozen=True)
class CatalogEntry:
    id: str
    kind: str
    name: str
    description: str = ""
    setups: tuple[str, ...] = ()
    languages: tuple[str, ...] = ()
    config_markers: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    install: str = ""
    undo: str = ""
    load_bearing: int = MIN_LOAD_BEARING
    why: str = ""
    # The vendor's own documentation, when a note declares it. Only a
    # skill-shaped entry needs it: S3.5 drafts from primary docs, and without
    # one there is nothing for `learn` to read.
    docs: tuple[str, ...] = ()
    # Written down, shown, branched on never.
    annotations: dict[str, Any] = field(default_factory=dict)

    @property
    def detect_names(self) -> frozenset[str]:
        return frozenset(n.lower() for n in (self.name, *self.aliases))


@dataclass(frozen=True)
class Catalog:
    setups: tuple[str, ...]
    entries: tuple[CatalogEntry, ...]


@dataclass(frozen=True)
class Gap:
    entry: CatalogEntry
    score: float
    # What the ranking actually saw, in order — the audit row.
    observables: list[str]
    install: str
    undo: str

    @property
    def id(self) -> str:
        return self.entry.id

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.entry.id,
            "kind": self.entry.kind,
            "name": self.entry.name,
            "why": self.entry.why or self.entry.description,
            "score": self.score,
            "observables": self.observables,
            "install": self.install,
            "undo": self.undo,
            "annotations": self.entry.annotations,
            # `plan._source_evidence` reads these back as the item's primary
            # docs; they are the vendor's pages, so the stamp is theirs too.
            **(
                {"sources": [{"url": u, "taint": TAINT} for u in self.entry.docs]}
                if self.entry.docs
                else {}
            ),
        }


# --- the reference catalog -----------------------------------------------------


def _strings(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    return tuple(str(v) for v in value)


def _load_bearing(value: Any, *, where: str) -> int:
    if value is None:
        return MIN_LOAD_BEARING
    try:
        rank = int(value)
    except (TypeError, ValueError) as exc:
        raise CatalogError(f"{where}: load_bearing is not a number: {value!r}") from exc
    if not MIN_LOAD_BEARING <= rank <= MAX_LOAD_BEARING:
        raise CatalogError(
            f"{where}: load_bearing {rank} outside {MIN_LOAD_BEARING}-{MAX_LOAD_BEARING}"
        )
    return rank


def _read_notes(notes_dir: Path) -> dict[str, tuple[dict, str]]:
    """Every hand-written note, keyed by the entry id it annotates or declares."""
    if not notes_dir.is_dir():
        return {}
    notes: dict[str, tuple[dict, str]] = {}
    for path in sorted(notes_dir.glob("*.md")):
        if path.name == "README.md":
            continue
        front, body = split_frontmatter(path.read_text(encoding="utf-8"))
        entry_id = front.get("entry")
        if not entry_id:
            kind, name = front.get("kind"), front.get("name")
            if not kind or not name:
                raise CatalogError(
                    f"{path.name}: names no entry (need `entry:` or `kind:`+`name:`)"
                )
            entry_id = f"{kind}:{name}"
        notes[str(entry_id)] = (front, body.strip())
    return notes


def _entry_from(generated: dict, note: tuple[dict, str] | None, entry_id: str) -> CatalogEntry:
    front, why = note or ({}, "")
    from_id = entry_id.split(":", 1)
    kind = str(generated.get("kind") or front.get("kind") or from_id[0])
    name = str(generated.get("name") or front.get("name") or from_id[-1])
    install = str(front.get("install") or generated.get("install", ""))
    undo = str(front.get("undo") or generated.get("undo", ""))
    if not install or not undo:
        raise CatalogError(f"{entry_id}: no reversible install step (need `install:` and `undo:`)")
    annotations = {k: front[k] for k in ("opinion",) if k in front}
    return CatalogEntry(
        id=entry_id,
        kind=kind,
        name=name,
        description=str(generated.get("description", "")),
        setups=_strings(generated.get("setups")),
        languages=_strings(front.get("languages") or generated.get("languages")),
        config_markers=_strings(generated.get("config_markers")) or (name,),
        aliases=_strings(front.get("detect")),
        install=install,
        undo=undo,
        load_bearing=_load_bearing(front.get("load_bearing"), where=entry_id),
        docs=_strings(front.get("docs") or generated.get("docs")),
        why=why,
        annotations=annotations,
    )


def load_catalog(
    catalog_file: Path = CATALOG_FILE, notes_dir: Path = NOTES_DIR
) -> Catalog:
    """The generated tier, with the hand-written tier merged over it."""
    try:
        record = json.loads(catalog_file.read_text(encoding="utf-8"))
    except OSError as exc:
        raise CatalogError(f"no reference catalog at {catalog_file}") from exc
    except json.JSONDecodeError as exc:
        raise CatalogError(f"{catalog_file} is not JSON: {exc}") from exc

    notes = _read_notes(notes_dir)
    setups = _strings(record.get("setups"))
    entries: list[CatalogEntry] = []
    seen: set[str] = set()
    for generated in record.get("entries") or ():
        entry_id = f"{generated.get('kind')}:{generated.get('name')}"
        entries.append(_entry_from(generated, notes.get(entry_id), entry_id))
        seen.add(entry_id)
    # A note may declare what no scan can see — a method, or a thing the owner
    # carries in his head. It stands in for the whole reference set.
    for entry_id, note in notes.items():
        if entry_id in seen:
            continue
        entries.append(_entry_from({"setups": list(setups)}, note, entry_id))
    entries.sort(key=lambda e: e.id)
    return Catalog(setups=setups, entries=tuple(entries))


# --- the observables -----------------------------------------------------------


def _present(record: dict) -> dict[str, set[str]]:
    """Lowercased names in the inventory, by kind, plus ``*`` for any kind."""
    by_kind: dict[str, set[str]] = {"*": set()}
    for entry in record.get("entries") or ():
        name = str(entry.get("name", "")).lower()
        by_kind.setdefault(str(entry.get("kind", "")), set()).add(name)
        by_kind["*"].add(name)
    return by_kind


def _repo_languages(record: dict) -> list[str]:
    return [
        str(entry["detail"]["primary_language"])
        for entry in record.get("entries") or ()
        if entry.get("kind") == "git_repo" and (entry.get("detail") or {}).get("primary_language")
    ]


def _config_blobs(record: dict) -> list[str]:
    """Every project-config string a marker could already appear in, lowercased."""
    blobs: list[str] = []
    for entry in record.get("entries") or ():
        if entry.get("kind") != "claude_project":
            continue
        detail = entry.get("detail") or {}
        parts: list[str] = []
        for key in ("mcp_servers", "enabled_mcpjson_servers", "allowed_tools"):
            parts += [str(v) for v in (detail.get(key) or ())]
        blobs.append(" ".join(parts).lower())
    return blobs


def _is_present(entry: CatalogEntry, present: dict[str, set[str]]) -> bool:
    kinds = _PRESENCE_KINDS.get(entry.kind, ("*",)) or ("*",)
    names = entry.detect_names
    return any(names & present.get(kind, set()) for kind in kinds)


def _score(
    entry: CatalogEntry,
    *,
    repo_languages: list[str],
    config_blobs: list[str],
    setups: tuple[str, ...],
    usage_weight: float = 0.0,
) -> tuple[float, list[str]]:
    wanted = set(entry.languages)
    repos = sum(1 for lang in repo_languages if lang in wanted) if wanted else 0
    references = sum(
        1
        for blob in config_blobs
        if any(marker.lower() in blob for marker in entry.config_markers)
    )
    carrying = len(entry.setups)
    score = (
        _W_LOAD_BEARING * entry.load_bearing
        + _W_SETUPS * carrying
        + _W_CONFIG * min(references, _CONFIG_CAP)
        + _W_REPOS * min(repos, _REPOS_CAP)
        + usage_weight
    )
    observables = [
        f"missing_kind={entry.kind}",
        f"repos_in_language={repos}/{len(repo_languages)}"
        f" ({','.join(entry.languages) or 'any'})",
        f"config_references={references}/{len(config_blobs)}",
        f"setups_carrying={carrying}/{len(setups) or 1}",
        f"load_bearing={entry.load_bearing}",
    ]
    if usage_weight:
        observables.append(f"usage_observed={usage_weight:+g}")
    return score, observables


def find_gaps(
    record: dict,
    catalog: Catalog | None = None,
    *,
    limit: int = DEFAULT_LIMIT,
    usage: dict[str, float] | None = None,
) -> list[Gap]:
    """Everything in the reference catalog this inventory does not have, ranked.

    Deterministic: the score is a weighted sum of counted observables and ties
    break on the entry id, so the same inputs always give the same order.
    ``usage`` is ``adoption.usage_observable``'s output, keyed by entry id;
    omitted, this is unchanged from before that observable existed.
    """
    catalog = catalog if catalog is not None else load_catalog()
    present = _present(record)
    repo_languages = _repo_languages(record)
    config_blobs = _config_blobs(record)
    usage = usage or {}

    gaps: list[Gap] = []
    for entry in catalog.entries:
        if _is_present(entry, present):
            continue
        score, observables = _score(
            entry,
            repo_languages=repo_languages,
            config_blobs=config_blobs,
            setups=catalog.setups,
            usage_weight=usage.get(entry.id, 0.0),
        )
        gaps.append(
            Gap(
                entry=entry,
                score=score,
                observables=observables,
                install=entry.install,
                undo=entry.undo,
            )
        )
    gaps.sort(key=lambda g: (-g.score, g.id))
    return gaps[:limit] if limit is not None else gaps


def render_markdown(gaps: list[Gap], *, total: int | None = None) -> str:
    lines = ["# Gaps", ""]
    if total is not None and total > len(gaps):
        lines += [f"Showing the {len(gaps)} most load-bearing of {total} missing.", ""]
    if not gaps:
        lines += ["Nothing in the reference catalog is missing.", ""]
    for gap in gaps:
        entry = gap.entry
        lines.append(f"## {entry.name} ({entry.kind}) — {gap.score:g}")
        lines.append("")
        if entry.why or entry.description:
            lines += [entry.why or entry.description, ""]
        lines.append("Evidence: " + "; ".join(gap.observables))
        lines.append("")
        lines.append(f"Add: `{gap.install}`")
        lines.append(f"Undo: `{gap.undo}`")
        if entry.annotations:
            lines.append(f"Annotations (not ranked on): {json.dumps(entry.annotations)}")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="hai-gaps")
    parser.add_argument("--inventory", default="var/inventory.json", type=Path)
    parser.add_argument("--md-out", default="var/gaps.md", type=Path)
    parser.add_argument("--limit", default=DEFAULT_LIMIT, type=int)
    args = parser.parse_args(argv)

    record = json.loads(args.inventory.read_text(encoding="utf-8"))
    catalog = load_catalog()
    ranked = find_gaps(record, catalog, limit=None)
    shown = ranked[: args.limit]
    args.md_out.parent.mkdir(parents=True, exist_ok=True)
    args.md_out.write_text(render_markdown(shown, total=len(ranked)), encoding="utf-8")
    print(f"{len(ranked)} gaps against {len(catalog.entries)} catalog entries")
    for gap in shown:
        print(f"  {gap.score:6.1f}  {gap.id}")
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
