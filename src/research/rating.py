"""Source quality: how much weight a page's claims deserve, decided by plain code.

Every source gets a rating from three things code can see: the kind of publisher (from the
link, through the editable table in ``source_rules.toml``), when it was published (from the
link or the top of the text), and how many independent sites say the same thing. Nothing here
calls a model, so a rating is the same on every run and the raw inputs are kept beside it for
anyone who disagrees. A claim whose every supporter is a weak kind (blog, forum, social post)
is *weak*: the page flags it and the presenter is told not to state it as fact.
"""

from __future__ import annotations

import fcntl
import functools
import hashlib
import html
import html.entities
import ipaddress
import json
import os
import re
import sys
import tomllib
import unicodedata
import uuid
from collections.abc import Collection, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation, localcontext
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
_GENERIC_SECOND_LEVELS = frozenset({"co", "com", "org", "net", "gov", "edu", "ac"})
# Content words (4+ characters) say what a claim is about; the numbers and the negators
# below say what it asserts, so two claims differing in either are never the same finding.
_WORD = re.compile(r"[^\W_]{4,}")
# A quantity: an optional currency symbol and minus, the number, then up to two words, a
# magnitude ("million") and a unit ("MB/s", "year", "°c"), joined by a space or a hyphen.
_QUANTITY = re.compile(
    r"(?P<sym>[$€£])?\s?(?P<neg>(?<!\w)-)?(?P<num>\d+(?:[.,]\d+)*)"
    r"(?:\s?(?P<tsym>[$€£])(?!\d))?"
    r"(?:(?P<gap1>[\s-])?(?P<w1>%|°?[a-z]+(?:/[a-z]+)?)(?:[\s-](?P<w2>°?[a-z]+(?:/[a-z]+)?))?)?"
)
_THOUSANDS = re.compile(r"\d{1,3}(?:,\d{3})+")
# One dot then exactly three digits, no leading zero: a thousands group or a decimal, by locale.
_LONE_GROUP = re.compile(r"[1-9]\d{0,2}\.\d{3}")
_NEGATOR = re.compile(
    r"\b(?:not|no|never|without|cannot|nor|none|neither|ne|pas|aucune?|jamais|sans)\b"
    r"|\b\w+n['’]t\b"
)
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
    similar: float
    old_years: int
    weak_kinds: frozenset[str]


def rules_version(rules: Rules) -> str:
    """A short hash of everything that decides a rating: the effective rules, the settings,
    the unit table and the classifier's own version. A stored label made under another
    version is replaced, never kept as "stronger"."""
    basis = json.dumps(
        [CLASSIFIER_VERSION, rules.rules, rules.similar, rules.old_years,
         sorted(rules.weak_kinds), _unit_table()],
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
        if key == "similar":
            ok = isinstance(value, int | float) and not isinstance(value, bool) and 0 <= value <= 1
            want = "a number from 0 to 1"
        elif key == "old_years":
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
        float(settings["similar"]),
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


# A wire dateline ("BRUSSELS (Reuters) -", "PARIS, Dec 3 (AFP) \u2014") says where, never what: only
# a known agency in the parentheses counts, so "NASA (Artemis) -" is content. Every piece is
# bounded and the pieces do not overlap, so a long run of spaces cannot make it backtrack.
WIRE_AGENCIES = (
    "Reuters", "AP", "AFP", "Bloomberg", "Belga", "dpa", "ANSA", "EFE", "Xinhua", "Kyodo", "PA",
    "UPI", "TASS",
)
_DATELINE = re.compile(
    r"\A\s*[A-Z\u00C0-\u00DE][A-Z\u00C0-\u00DE .'-]{0,40}"
    r"(?:,\s?[A-Za-z]{3,9}\.?\s\d{1,2})?"
    rf"\s?\((?i:{'|'.join(WIRE_AGENCIES)})\)\s?[-\u2013\u2014]\s?"
)
# Only an entity that ends in its semicolon: "&section=2" and "&copy2024" are text.
_ENTITY = re.compile(r"&(?:#\d+|#x[0-9a-fA-F]+|[A-Za-z]+);")


def _entity(m: re.Match) -> str:
    # html.unescape decodes an unknown name by its prefix ("&notit;"): only known names decode.
    if m[0].startswith("&#") or m[0][1:] in html.entities.html5:
        return html.unescape(m[0])
    return m[0]


def _fold(text: str) -> str:
    """One spelling of a text, for comparison only: composed accents (an NFD \u00e9 equals an NFC
    \u00e9), case folded, quotes unified, HTML entities ending in a semicolon decoded and a leading
    wire-agency dateline dropped. Nothing else is folded: an accent, a dotted abbreviation or a
    word can change what a claim says."""
    text = _ENTITY.sub(_entity, text)
    text = _DATELINE.sub("", unicodedata.normalize("NFC", text), count=1)
    return text.casefold().replace("\u2019", "'")


def words(text: str) -> frozenset[str]:
    return frozenset(_WORD.findall(_fold(text)))


CLASSIFIER_VERSION = 3  # bump when the classifier's code changes what a rule table decides


@functools.cache
def _unit_table() -> dict[str, Any]:
    return tomllib.loads(DEFAULT_RULES.read_text())["units"]


def _unit_groups() -> list[list[str]]:
    return _unit_table()["groups"]


@functools.cache
def _unit_names() -> dict[str, str]:
    """Every spelling of a unit to its first spelling in the ``[units]`` table."""
    return {spelling: group[0] for group in _unit_groups() for spelling in group}


def _decimal(text: str) -> Decimal | None:
    """The value of a written number, or ``None`` when it is not one (a version, an address).

    1,000 and 1000.0 are one number; "3,5" is a decimal comma; "1.000,5" is European. Two or
    more dots, or commas that are not thousands, are not a quantity: the caller keeps the
    raw text and compares it exactly.
    """
    if _LONE_GROUP.fullmatch(text):
        return None  # "1.000" is one or a thousand by locale: kept as written, never equated
    if _THOUSANDS.fullmatch(text):
        plain = text.replace(",", "")
    elif "." in text and "," in text:
        dot, comma = text.rfind("."), text.rfind(",")
        if text.count(".") > 1 and text.count(",") == 1 and comma > dot:
            plain = text.replace(".", "").replace(",", ".")
        elif text.count(",") > 1 and text.count(".") == 1 and dot > comma:
            plain = text.replace(",", "")
        else:
            return None
    elif text.count(",") == 1:
        plain = text.replace(",", ".")
    elif text.count(".") > 1 or "," in text:
        return None
    else:
        plain = text
    try:
        return Decimal(plain)
    except InvalidOperation:
        return None


def _quantity(m: re.Match[str]) -> tuple[str, str]:
    """(value, unit) of one match; a raw string stands for a number that is not a quantity."""
    table, names = _unit_table(), _unit_names()
    magnitudes: dict[str, int] = table["magnitudes"]
    value = _decimal(m["num"])
    unit_words = [w for w in (m["w1"], m["w2"]) if w]
    scale = 1
    # A one-letter magnitude (10m, 3k) only when written right against the number: "10 m" is metres.
    if unit_words and (word := unit_words[0]) in magnitudes and (len(word) > 1 or not m["gap1"]):
        scale = magnitudes[word]
        unit_words = unit_words[1:]
    word = unit_words[0] if unit_words else ""
    if "/" in word:  # a rate is its own unit: MB/s is neither MB nor s
        unit = "/".join(names.get(part, part) for part in word.split("/"))
    else:
        unit = names.get(word, "")
    symbol = m["sym"] or m["tsym"]
    if symbol and not unit:
        unit = table["symbols"][symbol]
    if value is None:
        return ("-" if m["neg"] else "") + m["num"], unit
    # The default context keeps 28 digits and would round a longer number: widen it to the
    # digits written plus the magnitude's.
    with localcontext() as ctx:
        ctx.prec = len(m["num"]) + 20
        value = -value * scale if m["neg"] else value * scale
        return format(value.normalize(), "f"), unit


def _asserts(text: str) -> tuple[frozenset[tuple[str, str]], bool]:
    """What a claim asserts beyond its topic: its quantities, and whether it is negated.

    A quantity is a number and, when the word after it is a known unit, that unit.
    """
    low = _fold(text)
    quantities = frozenset(_quantity(m) for m in _QUANTITY.finditer(low))
    return quantities, bool(_NEGATOR.search(low))


def _overlap(wa: frozenset[str], wb: frozenset[str], threshold: float) -> bool:
    return bool(wa and wb) and len(wa & wb) / len(wa | wb) >= threshold


def related_finding(a: str, b: str, threshold: float) -> bool:
    """Whether two claims share enough words to be about one thing: no judgement of what they say.

    A pair that passes may say the opposite ("approved" against "rejected") or swap who did
    what to whom, so it is shown as a related report and never counted as backing.
    """
    return _overlap(words(a), words(b), threshold)


_TOKEN = re.compile(r"#[^#]*#|[^\W_]+(?:'[^\W_]+)*")


def _tokens(text: str) -> list[str]:
    """Every word of a claim in order, short ones and negations included, each quantity as one
    token holding its value and unit so "1,000 MB" and "1000 MB" read alike and "5" against
    "6" never do."""
    table, names = _unit_table(), _unit_names()

    def quantity(m: re.Match[str]) -> str:
        value, unit = _quantity(m)
        spare = [
            w for w in (m["w1"], m["w2"]) if w and w not in table["magnitudes"] and w not in names
        ]
        return f" #{value}|{unit}# " + " ".join(spare) + " "

    return _TOKEN.findall(_QUANTITY.sub(quantity, _fold(text)))


def same_finding(a: str, b: str, threshold: float) -> bool:
    """Whether code is confident two claims are one restatement, so one may back the other.

    Only the same words in the same order and the same quantities: every word counts, the
    short ones and the negations too ("not", "failed", "pas"), so any other pair that shares
    words (a flipped verb, a swapped role, another place or day) is not confident and is
    shown as a related report by ``related_finding``. A closed list of opposites cannot
    decide contradiction; the price is that a real paraphrase also shows only as related.
    """
    ta, tb = _tokens(a), _tokens(b)
    return bool(ta) and ta == tb and _asserts(a) == _asserts(b)


@dataclass(frozen=True)
class ClaimRating:
    """A claim's backing: the other sites that say it, and whether it is only weak ones."""

    claim_id: str
    corroborators: tuple[str, ...]  # URLs of other-domain sources, one per domain
    weak: bool
    label: str
    weak_backers: int = 0  # how many of ``corroborators`` are of a weak kind
    rules_version: str = ""
    # URLs of other sites whose claim shares the words but that code is not confident says the
    # same thing; shown, never counted, never able to clear a warning.
    related: tuple[str, ...] = ()
    unrated_backers: int = 0  # how many of ``corroborators`` no rule rated (not weak, not known)

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def label(
    rating: SourceRating | None,
    corroborated_by: int,
    weak_backers: int = 0,
    unrated_backers: int = 0,
    related: int = 0,
) -> str:
    """The reader's line, e.g. "primary · 2025 · corroborated by 3 (+2 weak, 1 unrated report)".

    ``corroborated_by`` counts the rated backers that are not of a weak kind; weak ones, ones no
    rule rated and related reports show apart and never count towards it.
    """
    if rating is None:
        return "unrated"
    when = "undated" if rating.published is None else rating.published
    when += " (old)" if rating.old else ""
    backing = f"corroborated by {corroborated_by}" if corroborated_by else "uncorroborated"
    notes = []
    if weak_backers:
        notes.append(f"+{weak_backers} weak")
    if unrated_backers:
        notes.append(f"{unrated_backers} unrated report{'s' if unrated_backers > 1 else ''}")
    if related:
        notes.append(f"{related} related report{'s' if related > 1 else ''}")
    if unrated_backers or related:
        notes.append("not counted")
    if notes:
        backing += f" ({', '.join(notes)})"
    return " · ".join((rating.kind, when, backing))


def _evidence_order(
    ratings: Mapping[str, SourceRating], rules: Rules, entry: tuple[bool, str]
) -> tuple[bool, bool, int, str]:
    """Which of one site's pieces of evidence stands for it: confident before related, a
    backer that is not weak before a weak one, the stronger kind, then the link itself, so the
    answer never depends on the order the evidence arrived in."""
    confident, url = entry
    rating = ratings.get(url)
    kind = rating.kind if rating else UNRATED
    rank = KINDS.index(kind) if kind in KINDS else len(KINDS)
    return (not confident, kind in rules.weak_kinds, rank, url)


def rate_claims(
    claims: Iterable[tuple[str, str, str]],
    ratings: Mapping[str, SourceRating],
    rules: Rules,
    restated: Mapping[str, Iterable[str]] | None = None,
) -> dict[str, ClaimRating]:
    """Rate ``(claim id, text, source url)`` triples.

    ``restated`` maps a claim id to URLs that said the same thing but were dropped as
    duplicates of it by the run. A backer is another claim that ``same_finding`` is confident
    about, or a restating URL; corroboration counts distinct domains other than the claim's
    own. A claim that only shares words (``related_finding``) is listed as related and never
    counts. A site with several pieces of evidence counts once, by ``_evidence_order``.
    """
    triples = list(claims)
    version = rules_version(rules)
    out: dict[str, ClaimRating] = {}
    for claim_id, text, url in triples:
        own = domain_of(url)
        evidence: dict[str, list[tuple[bool, str]]] = {}
        for other_id, other_text, other_url in triples:
            if other_id == claim_id:
                continue
            if same_finding(text, other_text, rules.similar):
                evidence.setdefault(domain_of(other_url), []).append((True, other_url))
            elif related_finding(text, other_text, rules.similar):
                evidence.setdefault(domain_of(other_url), []).append((False, other_url))
        for extra in (restated or {}).get(claim_id, ()):
            evidence.setdefault(domain_of(extra), []).append((True, extra))
        evidence.pop(own, None)
        chosen = {
            site: min(entries, key=lambda e: _evidence_order(ratings, rules, e))
            for site, entries in evidence.items()
        }
        support = {site: u for site, (confident, u) in sorted(chosen.items()) if confident}
        related = tuple(u for site, (confident, u) in sorted(chosen.items()) if not confident)
        rating = ratings.get(url)
        backers = [ratings.get(u) for u in support.values()]
        rated = [r for r in backers if r is not None and r.kind != UNRATED]
        weak_backers = sum(1 for r in rated if r.kind in rules.weak_kinds)
        unrated_backers = len(backers) - len(rated)
        # An unrated backer is not evidence of strength: only a rated one can clear a warning.
        kinds = {rating.kind if rating else UNRATED} | {r.kind for r in rated}
        out[claim_id] = ClaimRating(
            claim_id,
            tuple(support.values()),
            kinds <= rules.weak_kinds,
            label(
                rating,
                len(rated) - weak_backers,
                weak_backers,
                unrated_backers,
                len(related),
            ),
            weak_backers,
            version,
            related,
            unrated_backers,
        )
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
        f"rated {rule} back this; treat it as an opinion until a source of another kind says it."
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
    with open(path.with_name(path.name + ".lock"), "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _strength(claim: Mapping[str, Any]) -> tuple[bool, int]:
    return not claim["weak"], len(claim["corroborators"])


def replaces(was: Mapping[str, Any] | None, new: ClaimRating, settled: Collection[str]) -> bool:
    """Whether this run's rating replaces the stored one: the one rule ``save`` and the page
    both follow, so the file, the WEAK lines and what the cockpit reads never disagree."""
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
    (not weak, then more other sites backing it). A duplicate of a claim the page already
    carries, rated from fewer sources, never weakens the label it has.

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
_CLAIM_KEYS = {"weak": bool, "corroborators": list, "label": str}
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
