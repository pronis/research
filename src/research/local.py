"""Stage 1 reading, local: turn a question into pages from code, documents or the vault.

Plain code, no model. Each reader returns `FetchedPage`s the research loop reads one at a
time like web pages, so `wiki.grade` can check a quote against `page.text`. The text is a
verbatim excerpt of the file, so a quote graded by substring still matches; the path is
in the `file://` url.

The vault is private: the exclusions below are enforced in code before any file is
opened, and nothing here logs a path or a line from it.
"""

from __future__ import annotations

import math
import re
import shutil
import subprocess
import tomllib
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path

from .fetch import FetchedPage
from .pronis_env import env
from .taint import LOCAL

LOCAL_PLACES = ("code", "docs", "vault")

# Mirrors synth.SOURCE_CHARS (test_local pins them equal); importing synth would be circular.
EXCERPT_CHARS = 4000
MAX_FILE_BYTES = 1_000_000
RUN_TIMEOUT = 30
# Candidates scored per reader; rg lists files unordered, so this bounds the reading.
MAX_CANDIDATES = 200
# Words every question carries; sharing one says nothing about the subject.
STOPWORDS = frozenset(
    "what when where which does that this with from into have make used about there "
    "your their will would could should how why who whom whose".split()
    # How a request is phrased, never what it is about: the engine's model
    # rewords a question into "please examine the code and documentation", and a
    # vault one into "what did the owner write about ...".
    + "please examine explain describe tell show code documentation docs process".split()
    + "owner write wrote written notes private search find".split()
)
# Three-letter words a phrase is never built from; longer ones are STOPWORDS.
SHORT_STOPWORDS = frozenset(
    "the and for are was how why who not but can its our you all any has had did get out "
    "use via per one".split()
)
SOURCE_SUFFIXES = ("py", "ts", "tsx", "js", "rs", "sh", "toml")
# Directory names never read, in any place (compared lowercase).
SKIP_DIRS = frozenset({".venv", "node_modules", ".git", "var", ".hai-shared"})
# Never read from the vault, whatever matches.
VAULT_SKIP_DIRS = frozenset({"data mining", ".obsidian", ".trash", ".git"})
# Docs covers the memoryfield; code must not return its pages as source.
MEMORYFIELD = "memoryfield"
# Until F7b a box may hold only the old folder names, or both (one a link to the other).
OLD_MEMORYFIELD = "hai-memoryfield"
SIDECARS = frozenset({
    "engine", "context", "surface", "research", "senses", "senses-sources", "voice",
    "hands", "texting", "prospects", "money",
})  # fmt: skip

_WORD = re.compile(r"[a-z0-9_]{4,}")
_TOKEN = re.compile(r"[a-z0-9_]+")
_FILE_HEADER = re.compile(r"^\*\*`([^`]+)`\*\*")
_CODE_LINE = re.compile(r"^(\d+)\t(.*)$")


class LocalError(Exception):
    """A place cannot be read at all: its root is missing or its tool is not installed."""


def _hai_root() -> Path:
    return Path(env("PRONIS_RESEARCH_HAI_ROOT") or Path(__file__).resolve().parents[3])


def _configured_vault() -> str:
    """`private` in ~/.config/pronis/vaults.toml (PRONIS_VAULTS_FILE overrides it).

    The box's vault (hai-os D.179).
    """
    import tomllib
    path = Path(
        env("PRONIS_VAULTS_FILE") or "~/.config/pronis/vaults.toml"
    ).expanduser()
    try:
        return str(tomllib.loads(path.read_text(encoding="utf-8")).get("private") or "")
    except (FileNotFoundError, tomllib.TOMLDecodeError):
        return ""


def _vault_root() -> Path:
    configured = env("PRONIS_RESEARCH_VAULT") or _configured_vault()
    return Path(configured or "~/Documents/vault").expanduser()


#: The private vault's name among the owner's vaults; the one a call names by default.
PRIVATE = "private"


def _vaults_file() -> Path:
    return Path(env("PRONIS_VAULTS_FILE") or "~/.config/pronis/vaults.toml").expanduser()


def vaults() -> dict[str, Path]:
    """The owner's vaults by name: the private one, then each `[vaults] name = "path"` of
    their `vaults.toml` (a team vault, say). Read per call; no file is the private one
    alone, and a file that cannot be parsed raises rather than reading as empty."""
    found = {PRIVATE: _vault_root()}
    try:
        text = _vaults_file().read_text(encoding="utf-8")
    except FileNotFoundError:
        return found
    listed = tomllib.loads(text).get("vaults") or {}
    if not isinstance(listed, dict):
        raise ValueError("vaults.toml: [vaults] must be a table of name = path")
    for name, path in listed.items():
        if name != PRIVATE and isinstance(path, str) and path.strip():
            found[str(name)] = Path(path).expanduser()
    return found


def cardless() -> frozenset[str]:
    """Vaults the owner lets an agent pinned to them read without a card (`cardless = [...]`
    at the top of vaults.toml); never the private one. No file is none; a broken one raises."""
    try:
        text = _vaults_file().read_text(encoding="utf-8")
    except FileNotFoundError:
        return frozenset()
    listed = tomllib.loads(text).get("cardless") or []
    if not isinstance(listed, list) or not all(isinstance(v, str) for v in listed):
        raise ValueError("vaults.toml: cardless must be a list of vault names")
    return frozenset(listed) - {PRIVATE}


def keywords(question: str) -> list[str]:
    seen: dict[str, None] = {}
    for word in _WORD.findall(question.lower()):
        if word not in STOPWORDS:
            seen.setdefault(word)
    return list(seen)


def terms(question: str) -> list[str]:
    """Regex terms a page is scored on: each keyword, then each two adjacent words joined.

    "research run" in a question is `research_run`, `research.run` or `researchRun`
    in code; the joined pair is rare where its words are common, so it weighs more.
    """
    words = [w for w in _TOKEN.findall(question.lower())
             if len(w) >= 3 and w not in STOPWORDS and w not in SHORT_STOPWORDS]
    pairs = dict.fromkeys(f"{re.escape(a)}[-_. ]?{re.escape(b)}" for a, b in pairwise(words))
    return [*map(re.escape, keywords(question)), *pairs]


def _run(cmd: list[str]) -> str | None:
    """Stdout of a tool, or None when it failed or timed out; args are never a shell string."""
    try:
        done = subprocess.run(
            cmd, capture_output=True, text=True, timeout=RUN_TIMEOUT, errors="replace"
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    # rg exits 1 for "no match", which is an answer.
    return done.stdout if done.returncode in (0, 1) else None


def _readable(path: Path, root: Path, skip: frozenset[str]) -> Path | None:
    """The resolved path if it may be read, else None. Runs before any file is opened."""
    try:
        resolved = path.resolve()
        rel = resolved.relative_to(root.resolve())  # a symlink out of the root fails here
        lexical = path.relative_to(root)
    except (OSError, ValueError):
        return None
    for part in (*rel.parts, *lexical.parts):
        if part.lower() in skip or part.lower() in SKIP_DIRS:
            return None
    if resolved.is_relative_to(Path.home() / "whatsapp"):
        return None
    try:
        if not resolved.is_file() or resolved.stat().st_size > MAX_FILE_BYTES:
            return None
    except OSError:
        return None
    return resolved


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _window(text: str, kws: list[str]) -> str:
    """The EXCERPT_CHARS slice holding the most hits of the terms."""
    pattern = re.compile("|".join(kws), re.IGNORECASE)
    hits = [(m.start(), m.group()) for m in pattern.finditer(text)]
    if len(text) <= EXCERPT_CHARS or not hits:
        return text[:EXCERPT_CHARS]
    best_count, best_lo, lo = 0, 0, 0
    for hi, (pos, _) in enumerate(hits):
        while pos - hits[lo][0] >= EXCERPT_CHARS:
            lo += 1
        if hi - lo + 1 > best_count:
            best_count, best_lo = hi - lo + 1, lo
    start = hits[best_lo][0]
    start = text.rfind("\n", 0, start) + 1
    return text[start : start + EXCERPT_CHARS]


def excerpt(text: str, question: str) -> str:
    """What the model reads of one source: the EXCERPT_CHARS slice holding the most of the
    question's terms. A web page's opening is its navigation and introduction; the answer
    usually sits further down."""
    kws = terms(question)
    return _window(text, kws) if kws else text[:EXCERPT_CHARS]


def _bm25(texts: list[str], kws: list[str]) -> list[float]:
    """Okapi BM25 of each text against the regex terms, the set itself as the corpus.

    A keyword few texts hold weighs more than one most do, and a long text needs
    more hits to score as high: counting distinct keywords tied every file holding
    all of them, and the name broke the tie (live, 2026-10-24).
    """
    lowered = [text.lower() for text in texts]
    patterns = [re.compile(kw) for kw in kws]
    tfs = [[len(p.findall(low)) for p in patterns] for low in lowered]
    n = len(texts)
    avg = sum(map(len, lowered)) / n if n else 0
    avg = avg or 1  # every text empty
    idf = [
        math.log(1 + (n - df + 0.5) / (df + 0.5))
        for df in (sum(1 for tf in tfs if tf[i]) for i in range(len(kws)))
    ]
    k1, b = 1.2, 0.75
    return [
        sum(
            w * f * (k1 + 1) / (f + k1 * (1 - b + b * len(low) / avg))
            for w, f in zip(idf, tf, strict=True)
        )
        for low, tf in zip(lowered, tfs, strict=True)
    ]


def _page(path: Path, text: str) -> FetchedPage:
    mtime = datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat()
    return FetchedPage(url=f"file://{path}", text=text, fetched_at=mtime, taint=LOCAL)


def _is_test(url: str) -> bool:
    """Tests restate the question in their names and strings; the answer is the source."""
    parts = url.split("/")
    name = parts[-1]
    return "tests" in parts or name.startswith("test_") or name.rsplit(".", 1)[0].endswith("_test")


Scored = list[tuple[float, FetchedPage]]


def _rank(files: list[Path], kws: list[str], limit: int) -> Scored:
    # The excerpt is what the model reads, so it is what is scored: a whole big
    # file lost on length to small ones that held the words in passing.
    read = [
        (path, _window(text, kws)) for path in files[:MAX_CANDIDATES]
        if (text := _read(path)) is not None
    ]
    scores = _bm25([excerpt for _, excerpt in read], kws)
    scored = [(s, path, excerpt) for s, (path, excerpt) in zip(scores, read, strict=True) if s]
    scored.sort(key=lambda s: (_is_test(str(s[1])), -s[0], str(s[1])))
    return [(score, _page(path, excerpt)) for score, path, excerpt in scored[:limit]]


def _rg_files(roots: list[Path], kws: list[str], globs: list[str]) -> list[Path] | None:
    """Files under roots matching any keyword, most distinct keywords first."""
    counts = rg_counts(roots, kws, globs)
    return None if counts is None else sorted(counts, key=lambda path: (-counts[path], str(path)))


def rg_counts(roots: list[Path], kws: list[str], globs: list[str]) -> dict[Path, int] | None:
    """Files under roots matching any keyword, with how many distinct keywords each holds.

    One rg per keyword, so the ranking happens before `_rank`'s candidate cap: a
    question of common words matches thousands of files, and an unordered cut
    dropped the one that held them all (live, 2026-10-23). rg does not follow symlinks.
    """
    cmd = ["rg", "--files-with-matches", "--ignore-case", "--no-messages"]
    for glob in globs:
        cmd += ["-g", glob]
    counts: dict[Path, int] = {}
    for kw in kws:
        out = _run([*cmd, "-e", kw, "--", *map(str, roots)])
        if out is None:
            return None
        for line in out.splitlines():
            if line:
                counts[Path(line)] = counts.get(Path(line), 0) + 1
    return counts


def _memoryfield(root: Path) -> Path:
    return root / MEMORYFIELD if (root / MEMORYFIELD).is_dir() else root / OLD_MEMORYFIELD


def _repos(root: Path) -> list[Path]:
    field = _memoryfield(root).resolve()
    # A checkout and its link at the old name are one repository: read it once.
    found = {
        p.resolve(): p
        for p in sorted(root.iterdir())
        if p.is_dir()
        and (p.name.startswith("hai-") or p.name in SIDECARS or p.name == "EvolveJarvis")
        and p.resolve() != field
    }
    return sorted(found.values())


def _parse_codegraph(output: str, repo: Path) -> list[FetchedPage]:
    """One page per file section: the code lines with the `<lineno>\\t` prefix stripped."""
    pages: list[FetchedPage] = []
    rel = None
    runs: list[list[str]] = []
    last = None
    in_fence = False
    for line in output.splitlines():
        if not in_fence:
            header = _FILE_HEADER.match(line)
            if header:
                rel, runs, last = header.group(1), [], None
            elif line.startswith("```") and rel:
                in_fence = True
            continue
        if line.startswith("```"):
            in_fence = False
            path = _readable(repo / rel, repo, frozenset()) if rel else None
            text = "\n\n".join("\n".join(run) for run in runs)[:EXCERPT_CHARS]
            if path and text.strip():
                pages.append(_page(path, text))
            rel = None
            continue
        m = _CODE_LINE.match(line)
        if m:
            n = int(m.group(1))
            # A jump in line numbers is a separate symbol, not contiguous source.
            if last is None or n != last + 1:
                runs.append([])
            runs[-1].append(m.group(2))
            last = n
    return pages


def _read_code(question: str, kws: list[str], root: Path, max_sources: int) -> Scored:
    codegraph, rg = shutil.which("codegraph"), shutil.which("rg")
    if not codegraph and not rg:
        raise LocalError("neither codegraph nor rg is installed")
    pages: list[FetchedPage] = []
    if codegraph:
        for repo in [root, *_repos(root)]:
            if (repo / ".codegraph").is_dir():
                out = _run([codegraph, "explore", "--path", str(repo), "--max-files",
                            str(max_sources), question])
                pages += _parse_codegraph(out, repo) if out else []
    if rg:
        # Each sidecar named itself: hai-os's .gitignore lists them, and rg obeys it.
        found = _rg_files([root, *_repos(root)], kws, [f"*.{s}" for s in SOURCE_SUFFIXES]) or []
        files = [p for f in found if (p := _readable(f, root, frozenset()))]
        pages += [page for _, page in _rank(files, kws, max_sources)]
    seen: set[str] = set()
    unique = [p for p in pages if not (p.url in seen or seen.add(p.url))]
    # One scale for both tools: codegraph's own order ranked a benchmark script
    # above `research_run` for a question about starting a research run.
    scores = _bm25([page.text for page in unique], kws)
    ranked = sorted(zip(scores, unique, strict=True), key=lambda s: (_is_test(s[1].url), -s[0]))
    return ranked[:max_sources]


def _read_docs(kws: list[str], root: Path, max_sources: int) -> Scored:
    candidates = sorted((_memoryfield(root) / "pages").rglob("*.md"))
    candidates += sorted(root.glob("*.md")) + sorted((root / "docs").rglob("*.md"))
    for repo in _repos(root):
        candidates += sorted(repo.glob("*.md")) + sorted((repo / "docs").rglob("*.md"))
    files = [p for f in candidates if (p := _readable(f, root, frozenset()))]
    return _rank(files, kws, max_sources)


def _read_vault(kws: list[str], root: Path, max_sources: int) -> Scored:
    if not shutil.which("rg"):
        raise LocalError("rg is not installed")
    found = _rg_files([root], kws, ["*.md"])
    if found is None:
        raise LocalError("rg failed on the vault")
    files = [p for f in found if (p := _readable(f, root, VAULT_SKIP_DIRS))]
    return _rank(files, kws, max_sources)


def _read_scored(
    place: str, question: str, *, max_sources: int, roots: dict[str, Path] | None
) -> Scored:
    if place not in LOCAL_PLACES:
        raise ValueError(f"unknown local place {place!r}; expected one of {LOCAL_PLACES}")
    root = (roots or {}).get(place) or (_vault_root() if place == "vault" else _hai_root())
    root = Path(root)
    if not root.is_dir():
        raise LocalError(f"the {place} root is not a directory")
    kws = terms(question)
    if not kws or max_sources < 1:
        return []
    if place == "code":
        return _read_code(question, kws, root, max_sources)
    if place == "docs":
        return _read_docs(kws, root, max_sources)
    return _read_vault(kws, root, max_sources)


def read_local(
    place: str, question: str, *, max_sources: int, roots: dict[str, Path] | None = None
) -> list[FetchedPage]:
    return [
        page for _, page in _read_scored(place, question, max_sources=max_sources, roots=roots)
    ]


def best_local_score(
    place: str, question: str, *, roots: dict[str, Path] | None = None
) -> float:
    """The BM25 of the place's best source for the question, 0.0 when nothing matches.

    No model call: the same ranking `read_local` orders its pages by, so the score a
    selection judges a place on is the one that place's first source was read for.
    Tests rank last, so the best score is the best non-test source's when one exists.
    """
    scored = _read_scored(place, question, max_sources=1, roots=roots)
    return scored[0][0] if scored else 0.0
