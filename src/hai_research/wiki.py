"""Stage 2: the LLM-Wiki knowledge engine (Fabric Spec 5; Karpathy's LLM Wiki + LLM Wiki v2).

The wiki is the product, chat is the interface: knowledge compiles once into
topic/entity pages and compounds. Every claim carries its source URL, its
retrieval date and a *mechanical* evidence grade; a page has no confidence
number anywhere, because the compiler is the smallest, worst-calibrated model
in the stack. Pages are Markdown with AI-first frontmatter, and live only in a
review directory: vault notes are proposals until the owner promotes them.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from enum import Enum
from pathlib import Path

from .review import ReviewDir

QUOTED = "quoted"
PARAPHRASED = "paraphrased"
INFERRED = "inferred"
GRADES = (QUOTED, PARAPHRASED, INFERRED)
_GRADE_RANK = {INFERRED: 0, PARAPHRASED: 1, QUOTED: 2}

CURRENT = "current"
DISPUTED = "disputed"
STALE = "stale"

DEFAULT_MAX_AGE_DAYS = 90
DEFAULT_TOKEN_BUDGET = 2000
WIKILINK = re.compile(r"\[\[([^\]|#]+)(?:[|#][^\]]*)?\]\]")


def today() -> str:
    return datetime.now(UTC).date().isoformat()


def grade(source_url: str | None, quote: str | None, source_text: str | None) -> str:
    """The evidence grade is a fact about the record, never a judgement.

    quoted needs the verbatim span to actually occur in the fetched source;
    a URL without a verifiable span is paraphrased; no URL is inferred.
    """
    if not source_url:
        return INFERRED
    if quote and source_text and quote in source_text:
        return QUOTED
    return PARAPHRASED


@dataclass(frozen=True)
class Claim:
    text: str
    source_url: str | None = None
    retrieved_at: str = field(default_factory=today)
    grade: str = INFERRED
    quote: str | None = None
    authority: int = 0
    key: str | None = None
    status: str = CURRENT

    def __post_init__(self) -> None:
        if self.grade not in GRADES:
            raise ValueError(f"unknown evidence grade {self.grade!r}")
        if self.grade == QUOTED and not (self.quote and self.source_url):
            raise ValueError("a quoted claim needs both a verbatim span and a URL")
        if self.grade == INFERRED and self.source_url:
            raise ValueError("a claim with a source is at least paraphrased")

    @property
    def id(self) -> str:
        raw = f"{self.text}\n{self.source_url or ''}\n{self.quote or ''}"
        return hashlib.sha1(raw.encode()).hexdigest()[:10]

    def dominates(self, other: Claim) -> bool:
        """Newer, more authoritative and better-evidenced, none of them worse."""
        axes = (
            (self.retrieved_at, other.retrieved_at),
            (self.authority, other.authority),
            (_GRADE_RANK[self.grade], _GRADE_RANK[other.grade]),
        )
        return all(a >= b for a, b in axes) and any(a > b for a, b in axes)


def make_claim(
    text: str,
    *,
    source_url: str | None = None,
    quote: str | None = None,
    source_text: str | None = None,
    retrieved_at: str | None = None,
    authority: int = 0,
    key: str | None = None,
) -> Claim:
    g = grade(source_url, quote, source_text)
    return Claim(
        text=text,
        source_url=source_url,
        retrieved_at=retrieved_at or today(),
        grade=g,
        quote=quote if g == QUOTED else None,
        authority=authority,
        key=key,
    )


@dataclass(frozen=True)
class Superseded:
    claim: Claim
    by: str
    on: str


class Outcome(Enum):
    ADDED = "added"
    DUPLICATE = "duplicate"
    SUPERSEDED = "superseded"  # the new claim replaced its predecessor
    REJECTED = "rejected"  # the predecessor dominates; new claim filed to history
    DISPUTED = "disputed"  # axes disagree; both kept, research prompt raised


@dataclass
class Page:
    slug: str
    title: str
    kind: str = "topic"
    topics: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    status: str = CURRENT
    created: str = field(default_factory=today)
    updated: str = field(default_factory=today)
    digest: str = ""
    claims: list[Claim] = field(default_factory=list)
    history: list[Superseded] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    #: "owner" when the owner asked for this page himself (the cockpit), so his
    #: Talk list shows it; empty when an agent's run wrote it. Kept by every later run.
    asked_by: str = ""

    @property
    def sources(self) -> list[str]:
        seen: dict[str, None] = {}
        for c in self.claims:
            if c.source_url:
                seen.setdefault(c.source_url, None)
        return list(seen)

    def claim(self, claim_id: str) -> Claim | None:
        return next((c for c in self.claims if c.id == claim_id), None)

    def add(self, new: Claim, *, supersedes: str | None = None, on: str | None = None) -> Outcome:
        on = on or today()
        if self.claim(new.id) is not None:
            return Outcome.DUPLICATE
        old = self.claim(supersedes) if supersedes else self._predecessor(new)
        if old is None:
            self.claims.append(new)
            self.updated = on
            return Outcome.ADDED
        if supersedes or new.dominates(old):
            self._retire(old, by=new.id, on=on)
            self.claims.append(new)
            self.updated = on
            return Outcome.SUPERSEDED
        if old.dominates(new):
            self.history.append(Superseded(new, by=old.id, on=on))
            return Outcome.REJECTED
        # Recency, authority and grade disagree: an auto-resolution would erase
        # the disagreement signal, so both stay and the owner gets a prompt.
        self.claims = [replace(c, status=DISPUTED) if c is old else c for c in self.claims]
        self.claims.append(replace(new, status=DISPUTED))
        self.questions.append(
            f"Claims disagree on `{new.key}`: ^c-{old.id} ({old.retrieved_at}, {old.grade}, "
            f"a{old.authority}) vs ^c-{new.id} ({new.retrieved_at}, {new.grade}, "
            f"a{new.authority}). Re-verify both sources before either supersedes."
        )
        self.updated = on
        return Outcome.DISPUTED

    def _predecessor(self, new: Claim) -> Claim | None:
        if new.key is None:
            return None
        return next(
            (
                c
                for c in self.claims
                if c.key == new.key and c.text != new.text and c.status != DISPUTED
            ),
            None,
        )

    def _retire(self, old: Claim, *, by: str, on: str) -> None:
        self.claims = [c for c in self.claims if c is not old]
        self.history.append(Superseded(replace(old, status=CURRENT), by=by, on=on))

    def approx_tokens(self) -> int:
        return len(render(self)) // 4


# --- Markdown round-trip -----------------------------------------------------

_CLAIM_LINE = re.compile(
    r"^- (?P<text>.+?) \[(?P<grade>quoted|paraphrased|inferred)\](?:\((?P<url>[^)]*)\))?"
    r" · (?P<at>\d{4}-\d{2}-\d{2}) · a(?P<auth>\d+)(?: · k:(?P<key>\S+))?"
    r"(?: · (?P<status>disputed))? · \^c-(?P<id>[0-9a-f]{10})$"
)
_HISTORY_LINE = re.compile(
    r"^- (?P<on>\d{4}-\d{2}-\d{2}): \^c-(?P<by>[0-9a-f]{10}) superseded (?P<rest>- .+)$"
)


def _claim_lines(c: Claim) -> list[str]:
    src = f"({c.source_url})" if c.source_url else ""
    key = f" · k:{c.key}" if c.key else ""
    status = f" · {c.status}" if c.status == DISPUTED else ""
    head = f"- {c.text} [{c.grade}]{src} · {c.retrieved_at} · a{c.authority}{key}{status}"
    lines = [f"{head} · ^c-{c.id}"]
    if c.quote:
        lines.append(f"  > {c.quote}")
    return lines


def _yaml_list(items: list[str]) -> str:
    return "[" + ", ".join(f'"{i}"' for i in items) + "]"


def render(page: Page) -> str:
    fm = [
        "---",
        f"title: {page.title}",
        f"type: {page.kind}",
        f"topics: {_yaml_list(page.topics)}",
        f"status: {page.status}",
        f"created: {page.created}",
        f"updated: {page.updated}",
        f"sources: {_yaml_list(page.sources)}",
        f"links: {_yaml_list(f'[[{link}]]' for link in page.links)}",
        *([f"asked_by: {page.asked_by}"] if page.asked_by else []),
        "---",
    ]
    body = [f"# {page.title}", ""]
    if page.digest:
        body += [page.digest.strip(), ""]
    body.append("## Claims")
    for c in page.claims:
        body += _claim_lines(c)
    if page.questions:
        body += ["", "## Open questions"] + [f"- {q}" for q in page.questions]
    if page.history:
        body += ["", "## History"]
        for h in page.history:
            first, *rest = _claim_lines(h.claim)
            body += [f"- {h.on}: ^c-{h.by} superseded {first}"] + rest
    body += ["", "## Related"] + [f"- [[{link}]]" for link in page.links]
    return "\n".join(fm + [""] + body) + "\n"


def _parse_list(raw: str) -> list[str]:
    raw = raw.strip()[1:-1].strip()
    return [x.strip().strip('"') for x in raw.split(",") if x.strip()]


def _parse_claim(match: re.Match[str], quote: str | None) -> Claim:
    return Claim(
        text=match["text"],
        source_url=match["url"] or None,
        retrieved_at=match["at"],
        grade=match["grade"],
        quote=quote,
        authority=int(match["auth"]),
        key=match["key"],
        status=match["status"] or CURRENT,
    )


def parse(text: str, slug: str) -> Page:
    head, _, body = text.partition("\n---\n")
    fm: dict[str, str] = {}
    for line in head.splitlines()[1:]:
        k, _, v = line.partition(":")
        fm[k.strip()] = v.strip()
    page = Page(
        slug=slug,
        title=fm.get("title", slug),
        kind=fm.get("type", "topic"),
        topics=_parse_list(fm.get("topics", "[]")),
        links=[link.strip("[]") for link in _parse_list(fm.get("links", "[]"))],
        status=fm.get("status", CURRENT),
        created=fm.get("created", today()),
        updated=fm.get("updated", today()),
        asked_by=fm.get("asked_by", ""),
    )
    section = ""
    digest: list[str] = []
    pending: tuple[str, re.Match[str], str | None] | None = None

    def flush() -> None:
        nonlocal pending
        if pending is None:
            return
        kind, m, extra = pending
        if kind == "claim":
            page.claims.append(_parse_claim(m, extra))
        else:
            inner = _CLAIM_LINE.match(m["rest"])
            if inner:
                page.history.append(Superseded(_parse_claim(inner, extra), by=m["by"], on=m["on"]))
        pending = None

    for line in body.splitlines():
        if line.startswith("## "):
            flush()
            section = line[3:].strip()
            continue
        if line.startswith("  > ") and pending is not None:
            pending = (pending[0], pending[1], line[4:])
            continue
        flush()
        if section == "Claims" and (m := _CLAIM_LINE.match(line)):
            pending = ("claim", m, None)
        elif section == "History" and (m := _HISTORY_LINE.match(line)):
            pending = ("history", m, None)
        elif section == "Open questions" and line.startswith("- "):
            page.questions.append(line[2:])
        elif section == "" and line.strip() and not line.startswith("# "):
            digest.append(line)
    flush()
    page.digest = "\n".join(digest).strip()
    return page


# --- The wiki directory: ingest / lint, plus the re-verification stub -------


@dataclass(frozen=True)
class Finding:
    slug: str
    kind: str  # orphan | dead_link | no_links | stale | oversize
    detail: str = ""


@dataclass(frozen=True)
class ReverifyEstimate:
    claims: int
    fetches: int
    est_seconds: float
    est_tokens: int


def claim_identity(claim: Claim) -> str:
    """Stable cross-run identity: normalized text plus source URL.

    Never the raw `text` (the model's phrasing of the same fact varies run
    to run) and never `key` (a background proposal has none
    until a page decides one) — this is the one thing that stays constant
    when the same finding is surfaced again.
    """
    normalized = re.sub(r"\s+", " ", claim.text.strip().lower())
    raw = f"{normalized}\x1f{claim.source_url or ''}"
    return hashlib.sha1(raw.encode()).hexdigest()


class SeenLog:
    """Persistent record of accepted claim identities, consulted before a
    new one is proposed.

    Backed by `review.ReviewDir` — the same git-backed per-pass mechanism
    every other background draft lands on — rather than a third store; a
    read is a plain file read (a lookup, not a search), a write is one
    `ReviewDir.write` commit.
    """

    _KIND = "claims"
    _FILE = "seen.txt"

    def __init__(self, root: str | Path) -> None:
        self._root = Path(root)

    def _path(self) -> Path:
        return self._root / self._KIND / self._FILE

    def _ids(self) -> set[str]:
        path = self._path()
        if not path.exists():
            return set()
        return set(path.read_text().splitlines())

    def seen(self, claim: Claim) -> bool:
        return claim_identity(claim) in self._ids()

    def record(self, claim: Claim) -> None:
        ids = self._ids()
        ids.add(claim_identity(claim))
        content = "\n".join(sorted(ids)) + "\n"
        ReviewDir(self._root).write(self._KIND, self._FILE, content, note="claim accepted")


class Wiki:
    """Pages under one review directory — drafts, never the vault itself."""

    def __init__(self, review_dir: str | Path) -> None:
        self.root = Path(review_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        self.seen = SeenLog(self.root / ".seen")

    def path(self, slug: str) -> Path:
        return self.root / f"{slug}.md"

    def slugs(self) -> list[str]:
        return sorted(p.stem for p in self.root.glob("*.md"))

    def load(self, slug: str) -> Page:
        return parse(self.path(slug).read_text(), slug)

    def save(self, page: Page) -> Path:
        if not page.links:
            raise ValueError(f"page {page.slug!r} has no wikilinks; they are mandatory")
        path = self.path(page.slug)
        path.write_text(render(page))
        return path

    def ingest(self, page: Page, claims: list[Claim], *, on: str | None = None) -> list[Outcome]:
        outcomes = []
        for c in claims:
            if self.seen.seen(c):
                outcomes.append(Outcome.DUPLICATE)
                continue
            outcome = page.add(c, on=on)
            if outcome != Outcome.REJECTED:
                self.seen.record(c)
            outcomes.append(outcome)
        self.save(page)
        return outcomes

    def lint(
        self,
        *,
        as_of: str | None = None,
        max_age_days: int = DEFAULT_MAX_AGE_DAYS,
        token_budget: int = DEFAULT_TOKEN_BUDGET,
    ) -> list[Finding]:
        """The cheap pass only: structure and age. Never touches a source."""
        # Imported here: `.vetter` pulls openjarvis's skills (half a second) into
        # every CLI call, and only the lint uses it.
        from .vetter import size_violation

        pages = {slug: self.load(slug) for slug in self.slugs()}
        inbound = {slug: 0 for slug in pages}
        findings: list[Finding] = []
        cutoff = date.fromisoformat(as_of or today())
        for slug, page in pages.items():
            if not page.links:
                findings.append(Finding(slug, "no_links"))
            for link in page.links:
                if link in inbound and link != slug:
                    inbound[link] += 1
                elif link not in inbound:
                    findings.append(Finding(slug, "dead_link", link))
            age = (cutoff - date.fromisoformat(page.updated)).days
            if age > max_age_days and page.status != STALE:
                page.status = STALE
                self.path(slug).write_text(render(page))
                findings.append(Finding(slug, "stale", f"{age} days"))
            # Same size lint R4 vets skills with (Spec 5 context economy) — one rule, two callers.
            if (violation := size_violation(render(page), budget=token_budget)) is not None:
                findings.append(Finding(slug, "oversize", violation))
        findings += [Finding(slug, "orphan") for slug, n in inbound.items() if n == 0]
        return findings


def plan_reverification(
    pages: list[Page],
    *,
    seconds_per_fetch: float = 3.0,
    tokens_per_claim: int = 1500,
) -> ReverifyEstimate:
    """Cost the owner-triggered pass; nothing is fetched here.

    Re-verification is Stage 1 again per claim — a fetch per distinct source
    and a read of the claim against it — so it is budgeted and approved
    before it runs, never folded into the cheap lint.
    """
    claims = [c for p in pages for c in p.claims if c.source_url]
    urls = {c.source_url for c in claims}
    return ReverifyEstimate(
        claims=len(claims),
        fetches=len(urls),
        est_seconds=len(urls) * seconds_per_fetch,
        est_tokens=len(claims) * tokens_per_claim,
    )


def reverify(pages: list[Page]) -> None:
    raise NotImplementedError(
        "re-verification is a budgeted owner-triggered pass: run plan_reverification, "
        "approve the estimate, then wire Stage 1's fetch_page per claim"
    )
