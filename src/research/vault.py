"""Talk's quick look into the owner's private vault: names first, one note on approval.

`find` lists notes by name (path and last change) and never opens one, except the
vault's own map (`Vault Map.md`) and each top folder's `description:` from its folder note
(`Folder/Folder.md`) when asked for an overview; with `inside` it lists the
notes whose text holds the words, still by name only. `read` returns one note's text,
and the engine asks the owner before every call to it (`ALWAYS_ASK`). Both refuse what
`local._readable` refuses: Data Mining, .obsidian, .trash, a link out of the vault.
A question these cannot answer goes to `research_private`, a local research run over
the same vault. Nothing here logs a path or a line from the vault.
"""

from __future__ import annotations

import os
import shutil
from datetime import datetime
from pathlib import Path

from .local import SKIP_DIRS, VAULT_SKIP_DIRS, _readable, keywords, rg_counts
from .skills import LibraryError, split_frontmatter

MAP_NOTE = "Vault Map.md"
MAP_CHARS = 4000
#: How much of a folder note's `description:` the overview shows beside the folder.
FOLDER_NOTE_CHARS = 240
#: How many of a top folder's own folders the overview names.
SUBFOLDERS_SHOWN = 8
LIST_DEFAULT = 15
LIST_MAX = 40
READ_CHARS = 6000
READ_MAX = 12000
NOTE_SUFFIX = ".md"

#: What every empty or partial answer ends on, so a small model knows its next step.
DEEPER = (
    "To search inside the notes for an answer, call research_private: a local research"
    " run over the vault, which asks the owner first and writes a cited page."
)


def _skipped(name: str) -> bool:
    low = name.lower()
    return low in VAULT_SKIP_DIRS or low in SKIP_DIRS or low.startswith(".")


def _notes(base: Path, root: Path) -> list[Path]:
    """Every note under base that may be read, resolved; skipped folders are never entered."""
    found = []
    for folder, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if not _skipped(d)]
        for name in files:
            path = Path(folder) / name
            if name.endswith(NOTE_SUFFIX) and (path := _readable(path, root, VAULT_SKIP_DIRS)):
                found.append(path)
    return found


def _changed(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d")


def _dated(path: Path, text: str) -> str:
    """When a note was last written, for the reader of its text. A sync rewrites the file's own
    date: a plan of October read as changed in late December was quoted as new (2027-01-02)."""
    try:
        said = str(split_frontmatter(text)[0].get("updated") or "").strip()[:10]
        datetime.strptime(said, "%Y-%m-%d")
    except (LibraryError, ValueError):
        said = ""
    saved = _changed(path)
    if said in ("", saved):
        return f"last changed {saved}"
    return f"updated {said} by its own date (file saved {saved}, which a sync alone can change)"


def _folder(root: Path, folder: str) -> Path | None:
    """The folder inside the vault a caller named, or None when it is outside or skipped."""
    base = (root / folder.strip().strip("/")).resolve()
    try:
        rel = base.relative_to(root.resolve())
    except ValueError:
        return None
    if any(_skipped(part) for part in rel.parts) or not base.is_dir():
        return None
    return base


def _missing(root: Path) -> str | None:
    if root.is_dir():
        return None
    return "No private vault on this box: nothing can be looked up in the owner's notes here."


def _holds(folder: Path, root: Path) -> str:
    """What the folder's own note (`Folder/Folder.md`) says it holds, from its `description:`.

    The vault's convention puts a folder's purpose there, so this is the map of where things
    live, kept by whoever keeps the folder; the note's body is never shown.
    """
    path = _readable(folder / f"{folder.name}{NOTE_SUFFIX}", root, VAULT_SKIP_DIRS)
    if not path:
        return ""
    try:
        front, _ = split_frontmatter(path.read_text(encoding="utf-8", errors="replace"))
    except LibraryError:
        return ""
    said = front.get("description") if isinstance(front, dict) else None
    if not isinstance(said, str) or not said.strip():
        return ""
    said = " ".join(said.split())
    return said if len(said) <= FOLDER_NOTE_CHARS else said[: FOLDER_NOTE_CHARS - 1] + "…"


def overview(root: Path) -> str:
    """The vault's own map, then its top folders with how many notes each holds."""
    if gone := _missing(root):
        return gone
    lines = []
    if (map_path := _readable(root / MAP_NOTE, root, VAULT_SKIP_DIRS)):
        text = map_path.read_text(encoding="utf-8", errors="replace")
        lines += [f"The vault's map ({MAP_NOTE}):", text[:MAP_CHARS]]
        if len(text) > MAP_CHARS:
            lines.append(f"(map cut at {MAP_CHARS} characters)")
    else:
        lines.append(f"The vault has no {MAP_NOTE}.")
    lines.append(
        "Top folders (notes inside, all levels), then what the folder's own note says it holds:"
    )
    for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if entry.is_dir() and not entry.is_symlink() and not _skipped(entry.name):
            line = f"- {entry.name}/: {len(_notes(entry, root))} notes"
            try:
                subs = sorted((d.name for d in entry.iterdir() if d.is_dir()
                               and not d.is_symlink() and not _skipped(d.name)), key=str.lower)
            except OSError:  # one unreadable folder must not cost the whole map
                subs = []
            if subs:
                line += f"; folders inside: {', '.join(subs[:SUBFOLDERS_SHOWN])}"
            if len(subs) > SUBFOLDERS_SHOWN:
                line += f" and {len(subs) - SUBFOLDERS_SHOWN} more"
            if holds := _holds(entry, root):
                line += f". {holds}"
            lines.append(line)
    loose = [p for p in root.glob(f"*{NOTE_SUFFIX}") if _readable(p, root, VAULT_SKIP_DIRS)]
    lines.append(f"- (top level): {len(loose)} notes")
    lines.append("Call vault_find with words or a folder to list note names.")
    return "\n".join(lines)


def find(root: Path, query: str = "", folder: str = "", limit: int = LIST_DEFAULT,
         inside: bool = False) -> str:
    """Note names matching the words (in the path, or with `inside` in the text), best first."""
    if gone := _missing(root):
        return gone
    if not query.strip() and not folder.strip():
        return overview(root)
    limit = max(1, min(int(limit), LIST_MAX))
    base = root
    if folder.strip():
        if (base := _folder(root, folder)) is None:
            return (f"No folder {folder!r} in the vault (or it is one never read)."
                    " Call vault_find with no words to see the folders.")
    kws = keywords(query)
    if query.strip() and not kws:
        return ("None of those words can be searched: use words of four letters or more"
                " that name the subject (for example a project, person or month).")
    where = f" in {folder.strip().strip('/')}/" if folder.strip() else ""
    if inside and kws:
        if not shutil.which("rg"):
            return "Searching inside notes needs rg, which is not installed on this box. " + DEEPER
        counts = rg_counts([base], kws, [f"*{NOTE_SUFFIX}"])
        if counts is None:
            return "The search inside the notes failed. " + DEEPER
        scored = [(-n, -p.stat().st_mtime, p) for f, n in counts.items()
                  if (p := _readable(f, root, VAULT_SKIP_DIRS))]
        how = "most of the words in the text first, then newest"
    else:
        scored = []
        for path in _notes(base, root):
            rel = path.relative_to(root.resolve()).as_posix().lower()
            score = sum(kw in rel for kw in kws)
            if score or not kws:
                scored.append((-score, -path.stat().st_mtime, path))
        how = "most words in the name first, then newest" if kws else "newest first"
    hits = [path for *_, path in sorted(scored)]
    if not hits:
        what = "text" if inside else "name"
        return (f"No note{where} has those words in its {what}. That does not mean the"
                " vault lacks it: try other words, inside=true, or a folder. " + DEEPER)
    shown = hits[:limit]
    lines = [f"{len(hits)} notes{where} match ({how}); names only, nothing of their text:"]
    lines += [f"- {p.relative_to(root.resolve()).as_posix()} · last changed {_changed(p)}"
              for p in shown]
    if len(hits) > limit:
        lines.append(f"{len(hits) - limit} more not shown: add words, a folder, or a higher limit.")
    lines.append("Open one with vault_read and its path exactly as listed.")
    return "\n".join(lines)


def read(root: Path, path: str, start: int = 0, max_chars: int = READ_CHARS) -> tuple[bool, str]:
    """One note's text from `start`, at most `max_chars`; (False, why) when it may not be read."""
    if gone := _missing(root):
        return False, gone
    rel = path.strip().lstrip("/")
    note = _readable(root / rel, root, VAULT_SKIP_DIRS) if rel else None
    if note is None:
        return False, (f"No readable note at {path!r}: give the path exactly as vault_find"
                       " listed it. Data Mining, .obsidian and .trash are never read.")
    text = note.read_text(encoding="utf-8", errors="replace")
    start = max(0, int(start))
    end = start + max(1, min(int(max_chars), READ_MAX))
    head = (f"Note: {rel} · {_dated(note, text)} · {len(text)} characters;"
            f" showing {start}-{min(end, len(text))}.")
    if start >= len(text):
        return True, head + f"\nNothing after character {len(text)}: the note ends there."
    body = text[start:end]
    tail = (f"\n({len(text) - end} more characters: call vault_read with start={end}.)"
            if end < len(text) else "\n(End of the note.)")
    return True, f"{head}\n{body}{tail}"
