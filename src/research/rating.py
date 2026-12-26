"""Source quality: how much weight a page's claims deserve, decided by plain code.

Every source gets a rating from three things code can see: the kind of publisher (from the
link, through the editable table in ``source_rules.toml``), when it was published (from the
link or the top of the text), and how many independent sites say the same thing. Nothing here
calls a model, so a rating is the same on every run and the raw inputs are kept beside it for
anyone who disagrees. A claim whose every supporter is a weak kind (blog, forum, social post)
is *weak*: the page flags it and the presenter is told not to state it as fact.
"""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .pronis_env import env

DEFAULT_RULES = Path(__file__).with_name("source_rules.toml")
RULES_ENV = "PRONIS_RESEARCH_SOURCE_RULES"

PRIMARY, SECONDARY, TERTIARY = "primary", "secondary", "tertiary"
KINDS = (PRIMARY, SECONDARY, TERTIARY)
UNRATED = "unrated"
LOCAL = "local"  # a file of the owner's (code, docs, vault): no publisher to judge

WEAK_PREFIX = "WEAK"
_SECOND_LEVELS = frozenset({"co", "com", "org", "net", "gov", "edu", "ac"})
_WORD = re.compile(r"[a-z0-9]{4,}")
# /2025/03/ (year, month) or -2025-03-16 (a full date in a slug)
_URL_DATE = re.compile(
    r"/((?:19|20)\d\d)/(0[1-9]|1[0-2])(?:/|$)|[/_-]((?:19|20)\d\d)-(?:0[1-9]|1[0-2])-\d\d"
)
_TEXT_DATE = re.compile(r"\b((?:19|20)\d\d)-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b")
_MONTHS = (
    "january february march april may june july august september october november december"
)
_TEXT_DATE_WORDS = re.compile(
    rf"\b(?:{_MONTHS.replace(' ', '|')})\s+\d{{1,2}},?\s+((?:19|20)\d\d)\b", re.I
)
HEAD_CHARS = 800  # a byline is near the top; deeper dates are quotes of other things


class RulesError(ValueError):
    """The rules file is not usable; says which file and what is wrong."""


@dataclass(frozen=True)
class Rules:
    rules: tuple[dict[str, str], ...]
    similar: float
    old_years: int
    weak_kinds: frozenset[str]


def _check(rows: Sequence[Mapping[str, Any]], where: Path) -> list[dict[str, str]]:
    for row in rows:
        if row.get("kind") not in KINDS or not set(row) & {"host", "host_prefix", "path"}:
            raise RulesError(f"{where}: a rule needs a kind of {KINDS} and a host, path: {row}")
        if not set(row) <= {"kind", "host", "host_prefix", "path"}:
            raise RulesError(f"{where}: unknown key in rule {row}")
    return [dict(r) for r in rows]


def load_rules(path: str | Path | None = None) -> Rules:
    """Your file's rules first, then the shipped table; read on every call, not at import."""
    named = path or env(RULES_ENV)
    own = Path(named) if named else None
    shipped = tomllib.loads(DEFAULT_RULES.read_text())
    rows = _check(shipped["rule"], DEFAULT_RULES)
    settings = dict(shipped["settings"])
    if own is not None:
        try:
            mine = tomllib.loads(own.read_text())
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise RulesError(f"{own}: {exc}") from exc
        rows = _check(mine.get("rule", []), own) + rows
        settings |= mine.get("settings", {})
    weak = frozenset(settings["weak_kinds"])
    if not weak <= set(KINDS):
        raise RulesError(f"weak_kinds must be among {KINDS}, got {sorted(weak)}")
    return Rules(tuple(rows), float(settings["similar"]), int(settings["old_years"]), weak)


def host_of(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host.removeprefix("www.")


def domain_of(url: str) -> str:
    """The site that owns the page, so docs.python.org and python.org count once.

    shortcut: the last two labels, three under a short second level (co.uk); a full
    public-suffix list is the upgrade if a wrong merge shows up.
    """
    labels = host_of(url).split(".")
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVELS:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def _matches(rule: Mapping[str, str], host: str, path: str) -> bool:
    if "host" in rule and not (host == rule["host"] or host.endswith("." + rule["host"])):
        return False
    if "host_prefix" in rule and host.split(".")[0] != rule["host_prefix"]:
        return False
    return "path" not in rule or rule["path"] in path


def classify(url: str, rules: Rules) -> tuple[str, str]:
    """(kind, the rule that decided it, or why none did)."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return LOCAL, f"scheme {parts.scheme or 'none'}"
    host, path = host_of(url), parts.path.lower()
    for rule in rules.rules:
        if _matches(rule, host, path):
            return rule["kind"], ", ".join(f"{k}={v}" for k, v in rule.items() if k != "kind")
    return UNRATED, "no rule matches"


def published(url: str, text: str = "") -> tuple[str | None, str | None]:
    """(year, where it came from): the link's date, else one in the top of the text.

    A page with neither is undated, never guessed.
    """
    if m := _URL_DATE.search(urlsplit(url).path):
        return (m[1] or m[3]), "url"
    head = text[:HEAD_CHARS]
    if m := _TEXT_DATE.search(head):
        return m[1], "text"
    if m := _TEXT_DATE_WORDS.search(head):
        return m[1], "text"
    return None, None


@dataclass(frozen=True)
class SourceRating:
    """One source's rating with every input it was computed from."""

    url: str
    domain: str
    kind: str
    rule: str
    published: str | None
    published_from: str | None
    retrieved: str
    old: bool

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def rate_source(url: str, text: str, retrieved: str, rules: Rules) -> SourceRating:
    kind, rule = classify(url, rules)
    year, how = published(url, text)
    old = year is not None and int(retrieved[:4]) - int(year) > rules.old_years
    return SourceRating(url, domain_of(url), kind, rule, year, how, retrieved, old)


def words(text: str) -> frozenset[str]:
    return frozenset(_WORD.findall(text.lower()))


def same_finding(a: str, b: str, threshold: float) -> bool:
    wa, wb = words(a), words(b)
    return bool(wa and wb) and len(wa & wb) / len(wa | wb) >= threshold


@dataclass(frozen=True)
class ClaimRating:
    """A claim's backing: the other sites that say it, and whether it is only weak ones."""

    claim_id: str
    corroborators: tuple[str, ...]  # URLs of other-domain sources, one per domain
    weak: bool
    label: str

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def label(rating: SourceRating | None, corroborated_by: int) -> str:
    """The reader's line, e.g. "primary · 2025 · corroborated by 3"."""
    if rating is None:
        return "unrated"
    when = "undated" if rating.published is None else rating.published
    when += " (old)" if rating.old else ""
    backing = f"corroborated by {corroborated_by}" if corroborated_by else "uncorroborated"
    return " · ".join((rating.kind, when, backing))


def rate_claims(
    claims: Iterable[tuple[str, str, str]],
    ratings: Mapping[str, SourceRating],
    rules: Rules,
    restated: Mapping[str, Iterable[str]] | None = None,
) -> dict[str, ClaimRating]:
    """Rate ``(claim id, text, source url)`` triples.

    ``restated`` maps a claim id to URLs that said the same thing but were dropped as
    duplicates of it by the run. A supporter is another claim whose words overlap enough, or
    a restating URL; corroboration counts distinct domains other than the claim's own.
    """
    triples = list(claims)
    out: dict[str, ClaimRating] = {}
    for claim_id, text, url in triples:
        own = domain_of(url)
        support: dict[str, str] = {}
        for other_id, other_text, other_url in triples:
            if other_id != claim_id and same_finding(text, other_text, rules.similar):
                support.setdefault(domain_of(other_url), other_url)
        for extra in (restated or {}).get(claim_id, ()):
            support.setdefault(domain_of(extra), extra)
        support.pop(own, None)
        rating = ratings.get(url)
        kinds = {rating.kind if rating else UNRATED}
        kinds |= {r.kind for u in support.values() if (r := ratings.get(u)) is not None}
        out[claim_id] = ClaimRating(
            claim_id,
            tuple(support.values()),
            bool(kinds) and kinds <= rules.weak_kinds,
            label(rating, len(support)),
        )
    return out


def weak_question(text: str, label_: str) -> str:
    return (
        f"{WEAK_PREFIX}: {text} — only blogs, forums or social posts back this ({label_}); "
        "treat it as an opinion until a primary or secondary source says it."
    )


# --- stored beside the page: raw inputs, never inside the claim lines ---------------


def ratings_path(wiki_root: Path, slug: str) -> Path:
    return wiki_root / ".ratings" / f"{slug}.json"


def save(
    wiki_root: Path, slug: str, sources: Iterable[SourceRating], claims: Iterable[ClaimRating]
) -> None:
    """Merge into the page's file: an older run's sources and claims stay."""
    path = ratings_path(wiki_root, slug)
    stored = load(wiki_root, slug)
    stored["sources"] |= {s.url: s.to_json() for s in sources}
    stored["claims"] |= {c.claim_id: c.to_json() for c in claims}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(stored, indent=1, sort_keys=True))
    tmp.replace(path)


def load(wiki_root: Path, slug: str) -> dict[str, dict[str, Any]]:
    path = ratings_path(wiki_root, slug)
    if not path.exists():
        return {"sources": {}, "claims": {}}
    return json.loads(path.read_text())  # a corrupt file raises: never read as "unrated"


def annotate_markdown(markdown: str, stored: Mapping[str, Mapping[str, Any]]) -> str:
    """The page text with each claim's rating before its ``^c-`` id."""
    labels = {cid: c["label"] for cid, c in stored["claims"].items()}
    lines = []
    for line in markdown.splitlines():
        m = re.search(r" · \^c-([0-9a-f]{10})$", line)
        if m and m[1] in labels and not re.match(r"- \d{4}-\d\d-\d\d: ", line):
            line = f"{line[: m.start()]} · {labels[m[1]]}{line[m.start():]}"
        lines.append(line)
    return "\n".join(lines) + ("\n" if markdown.endswith("\n") else "")
