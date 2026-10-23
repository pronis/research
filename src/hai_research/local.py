"""Stage 1 reading, local: turn a question into pages from code, documents or the vault.

Plain code, no model. Each reader returns `FetchedPage`s the research loop reads one at a
time like web pages, so `wiki.grade` can check a quote against `page.text`. The text is a
verbatim excerpt of the file, so a quote graded by substring still matches; the path is
in the `file://` url.

The vault is private: the exclusions below are enforced in code before any file is
opened, and nothing here logs a path or a line from it.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from .fetch import FetchedPage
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
)
SOURCE_SUFFIXES = ("py", "ts", "tsx", "js", "rs", "sh", "toml")
# Directory names never read, in any place (compared lowercase).
SKIP_DIRS = frozenset({".venv", "node_modules", ".git", "var", ".hai-shared"})
# Never read from the vault, whatever matches.
VAULT_SKIP_DIRS = frozenset({"data mining", ".obsidian", ".trash", ".git"})
# Docs covers the memoryfield; code must not return its pages as source.
MEMORYFIELD = "hai-memoryfield"

_WORD = re.compile(r"[a-z0-9_]{4,}")
_FILE_HEADER = re.compile(r"^\*\*`([^`]+)`\*\*")
_CODE_LINE = re.compile(r"^(\d+)\t(.*)$")


class LocalError(Exception):
    """A place cannot be read at all: its root is missing or its tool is not installed."""


def _hai_root() -> Path:
    return Path(os.environ.get("HAI_RESEARCH_HAI_ROOT") or Path(__file__).resolve().parents[3])


def _vault_root() -> Path:
    return Path(os.environ.get("HAI_RESEARCH_VAULT") or "~/Documents/vault").expanduser()


def keywords(question: str) -> list[str]:
    seen: dict[str, None] = {}
    for word in _WORD.findall(question.lower()):
        if word not in STOPWORDS:
            seen.setdefault(word)
    return list(seen)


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


def _window(text: str, kws: list[str]) -> tuple[str, int]:
    """The EXCERPT_CHARS slice holding the most keyword hits, and how many keywords the file has."""
    pattern = re.compile("|".join(map(re.escape, kws)), re.IGNORECASE)
    hits = [(m.start(), m.group().lower()) for m in pattern.finditer(text)]
    distinct = len({k for _, k in hits})
    if len(text) <= EXCERPT_CHARS or not hits:
        return text[:EXCERPT_CHARS], distinct
    best_count, best_lo, lo = 0, 0, 0
    for hi, (pos, _) in enumerate(hits):
        while pos - hits[lo][0] >= EXCERPT_CHARS:
            lo += 1
        if hi - lo + 1 > best_count:
            best_count, best_lo = hi - lo + 1, lo
    start = hits[best_lo][0]
    start = text.rfind("\n", 0, start) + 1
    return text[start : start + EXCERPT_CHARS], distinct


def _score(text: str, kws: list[str]) -> tuple[int, int]:
    """Distinct keywords in a page, then how many hits: the order every reader ranks by."""
    lowered = text.lower()
    counts = [lowered.count(kw) for kw in kws]
    return sum(1 for c in counts if c), sum(counts)


def _page(path: Path, text: str) -> FetchedPage:
    mtime = datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat()
    return FetchedPage(url=f"file://{path}", text=text, fetched_at=mtime, taint=LOCAL)


def _rank(files: list[Path], kws: list[str], limit: int) -> list[FetchedPage]:
    scored = []
    for path in files[:MAX_CANDIDATES]:
        text = _read(path)
        if text is None:
            continue
        excerpt, distinct = _window(text, kws)
        if distinct:
            scored.append((distinct, path, excerpt))
    scored.sort(key=lambda s: (-s[0], str(s[1])))
    return [_page(path, excerpt) for _, path, excerpt in scored[:limit]]


def _rg_files(roots: list[Path], kws: list[str], globs: list[str]) -> list[Path] | None:
    """Files under roots matching any keyword, most distinct keywords first.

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
    return sorted(counts, key=lambda path: (-counts[path], str(path)))


def _repos(root: Path) -> list[Path]:
    return sorted(
        p
        for p in root.iterdir()
        if p.is_dir() and (p.name.startswith("hai-") or p.name == "EvolveJarvis")
        and p.name != MEMORYFIELD
    )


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


def _read_code(question: str, kws: list[str], root: Path, max_sources: int) -> list[FetchedPage]:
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
        found = _rg_files([root], kws, [f"*.{s}" for s in SOURCE_SUFFIXES]) or []
        files = [p for f in found if (p := _readable(f, root, frozenset()))]
        pages += _rank(files, kws, max_sources)
    seen: set[str] = set()
    unique = [p for p in pages if not (p.url in seen or seen.add(p.url))]
    # One scale for both tools: codegraph's own order ranked a benchmark script
    # above `research_run` for a question about starting a research run.
    unique.sort(key=lambda page: _score(page.text, kws), reverse=True)
    return unique[:max_sources]


def _read_docs(kws: list[str], root: Path, max_sources: int) -> list[FetchedPage]:
    candidates = sorted((root / MEMORYFIELD / "pages").rglob("*.md"))
    candidates += sorted(root.glob("*.md"))
    for repo in _repos(root):
        candidates += sorted(repo.glob("*.md")) + sorted((repo / "docs").rglob("*.md"))
    files = [p for f in candidates if (p := _readable(f, root, frozenset()))]
    return _rank(files, kws, max_sources)


def _read_vault(kws: list[str], root: Path, max_sources: int) -> list[FetchedPage]:
    if not shutil.which("rg"):
        raise LocalError("rg is not installed")
    found = _rg_files([root], kws, ["*.md"])
    if found is None:
        raise LocalError("rg failed on the vault")
    files = [p for f in found if (p := _readable(f, root, VAULT_SKIP_DIRS))]
    return _rank(files, kws, max_sources)


def read_local(
    place: str, question: str, *, max_sources: int, roots: dict[str, Path] | None = None
) -> list[FetchedPage]:
    if place not in LOCAL_PLACES:
        raise ValueError(f"unknown local place {place!r}; expected one of {LOCAL_PLACES}")
    root = (roots or {}).get(place) or (_vault_root() if place == "vault" else _hai_root())
    root = Path(root)
    if not root.is_dir():
        raise LocalError(f"the {place} root is not a directory")
    kws = keywords(question)
    if not kws or max_sources < 1:
        return []
    if place == "code":
        return _read_code(question, kws, root, max_sources)
    if place == "docs":
        return _read_docs(kws, root, max_sources)
    return _read_vault(kws, root, max_sources)
