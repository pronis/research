"""Stage 4's skill library: seeded, never cold, and one decider file on top.

Skills are agentskills.io packages (``<root>/<name>/SKILL.md`` plus optional
``scripts/``), read by OpenJarvis's own loader so the manifest here is exactly
the one the engine sees. A library refuses to load without at least one active
skill and the decider file — the verdict routes over the owner's curated set,
not over an empty directory (Spec 5 "Seeded, never cold"). ``staged/`` holds
skills drafted by learn-first: present on disk, validated, and invisible to
matching until the owner approves them (never auto-enabled).
"""

from __future__ import annotations

import math
import re
import shutil
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from openjarvis.skills.loader import load_skill_directory
from openjarvis.skills.parser import FIELD_MAPPING, SPEC_FIELDS, SkillParseError, SkillParser
from openjarvis.skills.types import SkillManifest

DECIDER_FILE = "DECIDER.md"
STAGED_DIR = "staged"
# Clarity only: a decider or a skill past this is the huge-instruction-list
# failure the small-model premise cannot survive (Spec 5 context economy).
DECIDER_TOKEN_BUDGET = 800
SKILL_TOKEN_BUDGET = 2500
# Lexical match score at or above which "a skill matches" (an observable).
MATCH_THRESHOLD = 0.25

# Field-survey P2 extras (Blueprint §14, from OpenHuman/mercury), on top of the
# agentskills.io base (SPEC_FIELDS) and OpenJarvis's own FIELD_MAPPING. The
# upstream parser is tolerant of these (stashed under
# metadata.openjarvis.original_frontmatter, warning only) — `model:` is
# already in FIELD_MAPPING and reaches the verdict's `model` binding unchanged.
# `triggers:` (senses-bus event patterns) and `allowed_tools:` (mercury's
# per-turn tool elevation, distinct from the skill-wide `allowed-tools:`) are
# new here: recognized by name and shape, matched only — no lane in this repo
# executes a trigger or elevates a tool from it yet.
TRIGGERS_FIELD = "triggers"
ALLOWED_TOOLS_FIELD = "allowed_tools"
P2_EXTRA_FIELDS = frozenset({TRIGGERS_FIELD, ALLOWED_TOOLS_FIELD})
KNOWN_FRONTMATTER_FIELDS = SPEC_FIELDS | set(FIELD_MAPPING) | P2_EXTRA_FIELDS
# A list field's own size budget (Spec 5 context economy) — not a per-item limit.
MAX_LIST_FIELD_ITEMS = 20

_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    "a an and are as at be by for from in into is it of on or the to use when with".split()
)


class LibraryError(Exception):
    """The library is cold, malformed, or a skill fails the parser."""


def approx_tokens(text: str) -> int:
    return math.ceil(len(text) / 4)


def tokens(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.lower()) if w not in _STOP]


@dataclass(frozen=True)
class Match:
    name: str
    score: float


def split_frontmatter(raw: str) -> tuple[dict, str]:
    """The same split OpenJarvis's loader does, kept strict: a bad block is an error."""
    if not raw.startswith("---"):
        return {}, raw
    rest = raw[3:].lstrip("\n")
    end = rest.find("\n---")
    if end == -1:
        raise LibraryError("unterminated frontmatter")
    try:
        front = yaml.safe_load(rest[:end]) or {}
    except yaml.YAMLError as exc:
        raise LibraryError(f"frontmatter is not YAML: {exc}") from exc
    if not isinstance(front, dict):
        raise LibraryError("frontmatter holds no named fields")
    return front, rest[end + 4 :].lstrip("\n")


def validate_skill_md(raw: str) -> SkillManifest:
    """OpenJarvis's strict parser, without the loader's legacy fallback masking errors."""
    front, body = split_frontmatter(raw)
    try:
        manifest = SkillParser().parse_frontmatter(front, markdown_content=body)
    except SkillParseError as exc:
        raise LibraryError(str(exc)) from exc
    if approx_tokens(raw) > SKILL_TOKEN_BUDGET:
        raise LibraryError(
            f"skill {manifest.name!r} is ~{approx_tokens(raw)} tokens, budget {SKILL_TOKEN_BUDGET}"
        )
    return manifest


def _p2_extra(manifest: SkillManifest, field_name: str) -> list[str]:
    """Read a P2 extra the upstream parser stashed unvalidated; type it here."""
    oj_meta = (manifest.metadata or {}).get("openjarvis") or {}
    original = oj_meta.get("original_frontmatter") or {}
    value = original.get(field_name)
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise LibraryError(f"skill {manifest.name!r}: {field_name!r} must be a list of strings")
    return list(value)


def skill_triggers(manifest: SkillManifest) -> list[str]:
    """Senses-bus event patterns that would auto-run this skill — matched, never executed here."""
    return _p2_extra(manifest, TRIGGERS_FIELD)


def skill_allowed_tools(manifest: SkillManifest) -> list[str]:
    """Mercury's variant: tools elevated for one turn only, distinct from ``allowed-tools``."""
    return _p2_extra(manifest, ALLOWED_TOOLS_FIELD)


@dataclass
class Library:
    root: Path
    decider: str
    active: dict[str, SkillManifest] = field(default_factory=dict)
    staged: dict[str, SkillManifest] = field(default_factory=dict)

    @classmethod
    def load(cls, root: str | Path) -> Library:
        root = Path(root).expanduser()
        decider_path = root / DECIDER_FILE
        if not decider_path.is_file():
            raise LibraryError(f"cold library: no {DECIDER_FILE} in {root}")
        decider = decider_path.read_text(encoding="utf-8")
        if approx_tokens(decider) > DECIDER_TOKEN_BUDGET:
            raise LibraryError(
                f"{DECIDER_FILE} is ~{approx_tokens(decider)} tokens, budget {DECIDER_TOKEN_BUDGET}"
            )
        library = cls(root=root, decider=decider)
        library.active = _load_dir(root, skip={STAGED_DIR})
        if not library.active:
            raise LibraryError(f"cold library: no skill under {root}")
        if (root / STAGED_DIR).is_dir():
            library.staged = _load_dir(root / STAGED_DIR)
        return library

    @classmethod
    def for_staging(cls, root: str | Path) -> Library:
        """A library that learn-first can stage a draft into, and nothing more.

        The coding lane drafts into the owner's own skill root, which has no
        decider and holds skills this parser was never shown, so neither is
        loaded: `stage` needs only the names already taken, to refuse a draft
        that would shadow one. Matching over this library returns nothing."""
        root = Path(root).expanduser()
        taken = {p.parent.name: None for p in root.glob("*/SKILL.md")}
        staged = {p.parent.name: None for p in (root / STAGED_DIR).glob("*/SKILL.md")}
        return cls(root=root, decider="", active=taken, staged=staged)  # type: ignore[arg-type]

    def match(self, task: str, *, exclude: Iterable[str] = ()) -> list[Match]:
        """Active skills ranked by lexical overlap with the task. Staged ones never appear."""
        skipped = set(exclude)
        scored = [
            Match(name, _score(task, manifest))
            for name, manifest in self.active.items()
            if name not in skipped
        ]
        return sorted((m for m in scored if m.score > 0), key=lambda m: (-m.score, m.name))

    def approve(self, name: str) -> Path:
        """The owner's act: a staged skill becomes active. Nothing else moves it."""
        if name not in self.staged:
            raise LibraryError(f"no staged skill {name!r}")
        src, dst = self.root / STAGED_DIR / name, self.root / name
        if dst.exists():
            raise LibraryError(f"active skill {name!r} already exists")
        shutil.move(str(src), str(dst))
        self.active[name] = self.staged.pop(name)
        return dst


def _load_dir(directory: Path, *, skip: set[str] = frozenset()) -> dict[str, SkillManifest]:
    loaded: dict[str, SkillManifest] = {}
    for child in sorted(p for p in directory.iterdir() if p.is_dir() and p.name not in skip):
        md = child / "SKILL.md"
        if not md.is_file():
            continue
        validate_skill_md(md.read_text(encoding="utf-8"))
        manifest = load_skill_directory(child)
        loaded[manifest.name] = manifest
    return loaded


def _score(task: str, manifest: SkillManifest) -> float:
    """Fraction of the task's words found in the skill's name, description and tags."""
    query = set(tokens(task))
    if not query:
        return 0.0
    fields = [manifest.name.replace("-", " "), manifest.description, *manifest.tags]
    haystack = set(tokens(" ".join(fields)))
    return len(query & haystack) / len(query)


def seed(dst: str | Path, source: str | Path, names: Sequence[str], decider: str) -> Library:
    """Copy the owner's curated skills into a fresh library root and write the decider."""
    dst, source = Path(dst).expanduser(), Path(source).expanduser()
    dst.mkdir(parents=True, exist_ok=True)
    for name in names:
        if not (source / name / "SKILL.md").is_file():
            raise LibraryError(f"curated skill {name!r} not found under {source}")
        shutil.copytree(source / name, dst / name, dirs_exist_ok=True)
    (dst / DECIDER_FILE).write_text(decider, encoding="utf-8")
    return Library.load(dst)
