"""Source quality: how much weight a page's claims deserve, decided by plain code.

Every source gets a rating from two things code can see: the kind of publisher (from the
link, through the editable table in ``source_rules.toml``) and when it was published (from the
link or the top of the text). Nothing here
calls a model, so a rating is the same on every run and the raw inputs are kept beside it for
anyone who disagrees. A claim whose source is a weak kind (blog, forum, social post)
is *weak*: the page flags it and the presenter is told not to state it as fact.
"""

from __future__ import annotations

import functools
import hashlib
import ipaddress
import json
import os
import re
import sys
import tomllib
import uuid
from collections.abc import Collection, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .pronis_env import env

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt

DEFAULT_RULES = Path(__file__).with_name("source_rules.toml")
RULES_ENV = "PRONIS_RESEARCH_SOURCE_RULES"

PRIMARY, SECONDARY, TERTIARY = "primary", "secondary", "tertiary"
KINDS = (PRIMARY, SECONDARY, TERTIARY)
UNRATED = "unrated"
LOCAL = "local"  # a file of the owner's (code, docs, vault): no publisher to judge

WEAK_PREFIX = "WEAK"
_GENERIC_SECOND_LEVELS = frozenset({"co", "com", "org", "net", "gov", "edu", "ac"})
# /2025/03/ (year, month) or -2025-03-16 (a full date in a slug)
_URL_DATE = re.compile(
    r"/((?:19|20)\d\d)/(0[1-9]|1[0-2])(?:/|$)|[/_-]((?:19|20)\d\d)-(?:0[1-9]|1[0-2])-\d\d"
)
_MONTHS = (
    "january february march april may june july august september october november december "
    "janvier février mars avril mai juin juillet août septembre octobre novembre décembre"
)
_MONTH = "(?:" + "|".join(_MONTHS.split()) + ")"
_DATES = (
    re.compile(r"\b((?:19|20)\d\d)-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])\b"),
    re.compile(rf"\b{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+((?:19|20)\d\d)\b", re.I),
    re.compile(rf"\b\d{{1,2}}(?:st|nd|rd|th|er)?\s+{_MONTH},?\s+((?:19|20)\d\d)\b", re.I),
)
# A text date counts only right after one of these: the first date in a page is often a
# quote of something else.
_DATE_CUE = re.compile(
    r"(?:published|updated|posted|last modified|modified|date|publiée?|mise? à jour)"
    r"\W{0,3}(?:on|le|à)?\W{0,3}",
    re.I,
)
CUE_REACH = 40  # characters after the cue in which its date must start
HEAD_CHARS = 800  # a byline is near the top; deeper dates are quotes of other things


class RulesError(ValueError):
    """The rules file is not usable; says which file and what is wrong."""


class RatingsError(ValueError):
    """A page's rating file is unreadable; says which file."""


@dataclass(frozen=True)
class Rules:
    rules: tuple[dict[str, str], ...]
    old_years: int
    weak_kinds: frozenset[str]


def rules_version(rules: Rules) -> str:
    """A short hash of everything that decides a rating: the effective rules, the settings
    and the classifier's own version. A stored label made under another
    version is replaced, never kept as "stronger"."""
    basis = json.dumps(
        [CLASSIFIER_VERSION, rules.rules, rules.old_years, sorted(rules.weak_kinds)],
        sort_keys=True,
    )
    return hashlib.sha1(basis.encode()).hexdigest()[:12]


_RULE_KEYS = ("host", "host_prefix", "path")


def _check(rows: Any, where: Path) -> list[dict[str, str]]:
    if not isinstance(rows, list):
        raise RulesError(f"{where}: 'rule' must be a list of [[rule]] tables")
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise RulesError(f"{where}: rule {i} must be a table")
        if row.get("kind") not in KINDS:
            raise RulesError(f"{where}: rule {i}: key 'kind' must be one of {KINDS}: {row}")
        if not set(row) & set(_RULE_KEYS):
            raise RulesError(f"{where}: rule {i} needs one of {_RULE_KEYS}: {row}")
        for key, value in row.items():
            if key not in ("kind", *_RULE_KEYS):
                raise RulesError(f"{where}: rule {i}: unknown key '{key}'")
            if not isinstance(value, str) or not value:
                raise RulesError(f"{where}: rule {i}: key '{key}' must be a non-empty string")
    return [dict(r) for r in rows]


def _settings(raw: Any, where: Path) -> dict[str, Any]:
    """Each setting checked for its type, so a typo stops the run naming the file and key."""
    if not isinstance(raw, dict):
        raise RulesError(f"{where}: 'settings' must be a table")
    for key, value in raw.items():
        if key == "old_years":
            ok = isinstance(value, int) and not isinstance(value, bool) and value >= 0
            want = "a whole number, 0 or more"
        elif key == "weak_kinds":
            ok = isinstance(value, list) and set(value) <= set(KINDS)
            want = f"a list drawn from {KINDS}"
        else:
            raise RulesError(f"{where}: unknown setting '{key}'")
        if not ok:
            raise RulesError(f"{where}: setting '{key}' must be {want}, got {value!r}")
    return dict(raw)


def load_rules(path: str | Path | None = None) -> Rules:
    """Your file's rules first, then the shipped table; read on every call, not at import."""
    named = path or env(RULES_ENV)
    own = Path(named) if named else None
    shipped = tomllib.loads(DEFAULT_RULES.read_text())
    rows = _check(shipped["rule"], DEFAULT_RULES)
    settings = _settings(shipped["settings"], DEFAULT_RULES)
    if own is not None:
        try:
            mine = tomllib.loads(own.read_text())
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise RulesError(f"{own}: {exc}") from exc
        rows = _check(mine.get("rule", []), own) + rows
        settings |= _settings(mine.get("settings", {}), own)
    return Rules(
        tuple(rows),
        int(settings["old_years"]),
        frozenset(settings["weak_kinds"]),
    )


def host_of(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    return host.removeprefix("www.")


@functools.cache
def _shared_suffixes() -> frozenset[str]:
    return frozenset(tomllib.loads(DEFAULT_RULES.read_text())["suffixes"]["shared"])


def domain_of(url: str) -> str:
    """The site that owns the page, so docs.python.org and python.org count once.

    A host under a shared suffix (github.io, blogspot.com, gov.uk) keeps one more label, so
    two authors on one platform stay two sites; an IP address is its own site.

    shortcut: a short list of shared suffixes in source_rules.toml plus the generic
    ``co.xx`` / ``com.xx`` shape, not the full public-suffix list; adopt that list if a
    wrong merge or split shows up.
    """
    host = host_of(url)
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return host
    labels = host.split(".")
    for take in (3, 2):  # the longest suffix first: s3.amazonaws.com before amazonaws.com
        if len(labels) > take and ".".join(labels[-take:]) in _shared_suffixes():
            return ".".join(labels[-take - 1 :])
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _GENERIC_SECOND_LEVELS:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def _matches(rule: Mapping[str, str], host: str, path: str) -> bool:
    """``host`` and ``path`` arrive lower-cased; a rule written in any case matches the same."""
    if "host" in rule:
        want = rule["host"].lower()
        if not (host == want or host.endswith("." + want)):
            return False
    if "host_prefix" in rule and host.split(".")[0] != rule["host_prefix"].lower():
        return False
    return "path" not in rule or rule["path"].lower() in path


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


def published(
    url: str, text: str = "", latest_year: int | None = None
) -> tuple[str | None, str | None]:
    """(year, where it came from): the link's date, else one the top of the text gives.

    A text date counts only right after a cue (published, updated, publié le ...); a year
    after ``latest_year`` (the year of the run) is a typo or a scheduled post, never used. A
    page with no usable date is undated, never guessed.
    """

    def usable(year: str) -> bool:
        return latest_year is None or int(year) <= latest_year

    if (m := _URL_DATE.search(urlsplit(url).path)) and usable(m[1] or m[3]):
        return (m[1] or m[3]), "url"
    head = text[:HEAD_CHARS]
    for cue in _DATE_CUE.finditer(head):
        window = head[cue.end() : cue.end() + CUE_REACH]
        for pattern in _DATES:
            m = pattern.match(window)
            if m and usable(m[1]):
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
    rules_version: str = ""

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def rate_source(url: str, text: str, retrieved: str, rules: Rules) -> SourceRating:
    kind, rule = classify(url, rules)
    this_year = int(retrieved[:4])
    year, how = published(url, text, this_year)
    old = year is not None and this_year - int(year) > rules.old_years
    return SourceRating(
        url, domain_of(url), kind, rule, year, how, retrieved, old, rules_version(rules)
    )


CLASSIFIER_VERSION = 4  # bump when the classifier's code changes what a rule table decides


@dataclass(frozen=True)
class ClaimRating:
    """A claim's rating: whether the source that backs it is of a weak kind, and the line shown."""

    claim_id: str
    weak: bool
    label: str
    rules_version: str = ""

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def label(rating: SourceRating | None) -> str:
    """The reader's line, e.g. "primary · 2025" or "tertiary · undated (old)"."""
    if rating is None:
        return "unrated"
    when = "undated" if rating.published is None else rating.published
    when += " (old)" if rating.old else ""
    return " · ".join((rating.kind, when))


def rate_claims(
    claims: Iterable[tuple[str, str]],
    ratings: Mapping[str, SourceRating],
    rules: Rules,
) -> dict[str, ClaimRating]:
    """Rate ``(claim id, source url)`` pairs.

    A claim is weak when the kind of its source is one of ``rules.weak_kinds``; a source no rule
    rated is not weak, and nothing else, such as another site saying the same thing, changes it.
    """
    version = rules_version(rules)
    out: dict[str, ClaimRating] = {}
    for claim_id, url in claims:
        rating = ratings.get(url)
        weak = rating is not None and rating.kind in rules.weak_kinds
        out[claim_id] = ClaimRating(claim_id, weak, label(rating), version)
    return out


def weak_rule(rules: Rules) -> str:
    """The configured weak rule as a reader reads it: "tertiary", "secondary or tertiary"."""
    return " or ".join(k for k in KINDS if k in rules.weak_kinds)


def weak_key(claim_id: str) -> str:
    """What a claim's open question starts with: the claim, never its changing label."""
    return f"{WEAK_PREFIX}[{claim_id}]: "


def weak_question(claim_id: str, text: str, rule: str) -> str:
    """The open question for a weak claim; ``rule`` is ``weak_rule``: what the setting says."""
    return (
        f"{weak_key(claim_id)}{text} — limited support in the sources checked: only sources "
        f"rated {rule} back this; treat it as an opinion."
    )


def sync_weak_questions(
    questions: list[str],
    claims: Iterable[tuple[str, str]],
    weak: Collection[str],
    held: Collection[str],
    rule: str,
    renew: Collection[str] | None = None,
) -> list[str]:
    """The page's questions with one WEAK line per weak claim, refreshed in place.

    A WEAK line written before claim ids existed (``WEAK: text — ...``) is matched by its
    text and rewritten in the new form, so the two never sit side by side.

    ``claims`` is ``(id, text)`` of this run's claims and ``weak`` the ids whose rating in force
    is weak (the saved one: ``page_weak``). A claim no longer weak loses its line; a weak one
    keeps its place and gets its text refreshed; a weak one the page carries (``held``: added
    on this run or already there as a duplicate) gets a line at the end if it had none, so a
    rule change that makes a duplicate weak shows on the page too, but only when it is in
    ``renew`` (the claim is new to the page or its weak flag changed since the stored rating;
    ``None`` means every held claim): a line the owner deleted by hand stays deleted on an
    unchanged re-ask. A claim the page does not carry (rejected by a stronger one) gets none.
    Lines of other claims and all other questions are untouched.
    """
    out = list(questions)
    for claim_id, text in claims:
        key = weak_key(claim_id)
        # The first commit wrote "WEAK: <text> — ..." with no id: it is this claim's line too.
        old = f"{WEAK_PREFIX}: {text} — "
        at = [i for i, q in enumerate(out) if q.startswith((key, old))]
        legacy = [i for i in at if out[i].startswith(old)]
        if claim_id not in weak:
            out = [q for i, q in enumerate(out) if i not in at]
        elif claim_id in held and at:
            out[at[0]] = weak_question(claim_id, text, rule)
            out = [q for i, q in enumerate(out) if i == at[0] or i not in at]
        elif claim_id in held and (renew is None or claim_id in renew):
            out.append(weak_question(claim_id, text, rule))
        elif legacy:  # a claim the page does not carry keeps an old-form line, rewritten
            out[legacy[0]] = weak_question(claim_id, text, rule)
            out = [q for i, q in enumerate(out) if i == legacy[0] or i not in legacy]
    return out


# --- stored beside the page: raw inputs, never inside the claim lines ---------------


def ratings_path(wiki_root: Path, slug: str) -> Path:
    return wiki_root / ".ratings" / f"{slug}.json"


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    """One writer at a time for a page's file, across threads and processes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "a") as handle:
        if fcntl:
            fcntl.flock(handle, fcntl.LOCK_EX)
        else:  # locks from the file position: byte 0, as the file stays empty
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        try:
            yield
        finally:
            if fcntl:
                fcntl.flock(handle, fcntl.LOCK_UN)
            else:
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def _strength(claim: Mapping[str, Any]) -> bool:
    return not claim["weak"]


def replaces(was: Mapping[str, Any] | None, new: ClaimRating, settled: Collection[str]) -> bool:
    """Whether this run's rating replaces the stored one: the one rule ``save`` and the page
    both follow, so the file, the WEAK lines and what the cockpit reads never disagree."""
    # The strength clause is a guard: within one rules version weak depends only on the source kind.
    return (
        was is None
        or was.get("rules_version") != new.rules_version
        or new.claim_id in settled
        or _strength(new.to_json()) >= _strength(was)
    )


def page_weak(
    stored: Mapping[str, Mapping[str, Any]],
    claims: Iterable[ClaimRating],
    settled: Collection[str],
) -> set[str]:
    """Ids of this run's claims that are weak under the rating ``save`` will leave stored."""
    return {
        c.claim_id
        for c in claims
        if (c.weak if replaces(stored.get(c.claim_id), c, settled) else stored[c.claim_id]["weak"])
    }


def save(
    wiki_root: Path,
    slug: str,
    sources: Iterable[SourceRating],
    claims: Iterable[ClaimRating],
    settled: Collection[str] = (),
) -> None:
    """Merge into the page's file: an older run's sources and claims stay.

    A stored claim is replaced by this run's rating when any of these holds, else it is kept:
    it was rated under other rules (``rules_version``: a fixed rule must be able to clear a
    wrong label), the page took the claim on this run (``settled``: the page lists it by this
    run's rating, so the store must say the same), or the new rating is at least as strong
    (not weak). A duplicate of a claim the page already
    carries never weakens the label it has.

    A source's entry is replaced when it is new, was rated under other rules, or when any
    claim was replaced, so a claim's label and the source it quotes never disagree.
    """
    path = ratings_path(wiki_root, slug)
    with _locked(path):
        stored = load(wiki_root, slug)
        replaced = False
        for c in claims:
            if replaces(stored["claims"].get(c.claim_id), c, settled):
                stored["claims"][c.claim_id] = c.to_json()
                replaced = True
        for s in sources:
            was = stored["sources"].get(s.url)
            if replaced or was is None or was.get("rules_version") != s.rules_version:
                stored["sources"][s.url] = s.to_json()
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
        try:
            tmp.write_text(json.dumps(stored, indent=1, sort_keys=True))
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


# Each stored entry's keys and the type a reader needs of each.
_CLAIM_KEYS = {"weak": bool, "label": str}
_SOURCE_KEYS = {"url": str, "kind": str}


def _entry_ok(entry: object, keys: Mapping[str, type]) -> bool:
    return isinstance(entry, dict) and all(
        isinstance(entry.get(key), kind) for key, kind in keys.items()
    )


def load(wiki_root: Path, slug: str) -> dict[str, dict[str, Any]]:
    """The page's stored ratings; a corrupt file raises ``RatingsError``, never reads as empty.

    An entry that is damaged on its own (a key missing, a value of the wrong type) is dropped
    with one notice on stderr, so a single hand edit never hides a whole page's labels.
    """
    path = ratings_path(wiki_root, slug)
    if not path.exists():
        return {"sources": {}, "claims": {}}
    try:
        data = json.loads(path.read_text())
        if not (isinstance(data["sources"], dict) and isinstance(data["claims"], dict)):
            raise TypeError("sources and claims must be objects")
        dropped = []
        for part, keys in (("claims", _CLAIM_KEYS), ("sources", _SOURCE_KEYS)):
            for name in [n for n, e in data[part].items() if not _entry_ok(e, keys)]:
                del data[part][name]
                dropped.append(f"{part[:-1]} {name}")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RatingsError(f"{path}: unreadable rating file ({exc})") from exc
    if dropped:
        # A hand edit costs its own entry, not the page's labels; the next ask re-rates it.
        print(f"{path}: dropped unreadable rating entries: {', '.join(dropped)}", file=sys.stderr)
    return data


def load_or_warn(wiki_root: Path, slug: str) -> tuple[dict[str, dict[str, Any]], str | None]:
    """``load``, but a corrupt file gives no ratings and a warning to show, not a crash."""
    try:
        return load(wiki_root, slug), None
    except RatingsError as exc:
        return {"sources": {}, "claims": {}}, f"ratings not shown: {exc}"


def annotate_markdown(markdown: str, stored: Mapping[str, Mapping[str, Any]]) -> str:
    """The page text with each claim's rating before its ``^c-`` id."""
    labels = {cid: c["label"] for cid, c in stored["claims"].items()}
    lines = []
    for line in markdown.splitlines():
        m = re.search(r" · \^c-([0-9a-f]{10})$", line)
        if m and m[1] in labels and not re.match(r"- \d{4}-\d\d-\d\d: ", line):
            line = f"{line[: m.start()]} · {labels[m[1]]}{line[m.start() :]}"
        lines.append(line)
    return "\n".join(lines) + ("\n" if markdown.endswith("\n") else "")
