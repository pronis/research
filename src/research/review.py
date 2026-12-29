"""The review directory: one git repository, every background pass a commit.

OpenHuman's memory-diff-as-git and nanobot's dream-as-commits are one
mechanism (PRD field-survey P1): drafts a background pass produces — R2's
wiki pages, R4's staged skills, AL2's identity drafts, BG1's proposals —
land under one git-backed directory, one commit per pass, machine-written.
The owner returning after a week reads `since()` grouped by kind instead of
a folder diff, and a bad pass is one `restore()` away from undone. No lane's
existing writer is rewired here; this is the shared mechanism they can all
land on.
"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

_GIT_AUTHOR = "pronis review <review@localhost>"


class ReviewError(Exception):
    pass


@dataclass(frozen=True)
class Change:
    commit: str
    kind: str
    message: str
    date: str
    paths: tuple[str, ...]


def _run(root: Path, *args: str) -> str:
    result = subprocess.run(  # noqa: S603 - fixed argv, git only, our own repo
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise ReviewError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


class ReviewDir:
    """A directory of draft files, kept as a git repo grouped by kind (subdir)."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        if not (self.root / ".git").exists():
            _run(self.root, "init", "-q")
            _run(self.root, "config", "user.name", "pronis-review-bot")
            _run(self.root, "config", "user.email", "review@localhost")

    def write(
        self,
        kind: str,
        relpath: str,
        content: str,
        *,
        note: str | None = None,
        also: Sequence[str] = (),
    ) -> str:
        """Write one file under `kind/relpath` and commit it as one pass.

        `also` names other files under `kind` (written by the caller already) that join the
        same commit when they exist; one that is absolute or leaves `kind` raises ``ValueError``.
        `restore` still puts back one path, so undoing the page leaves its sidecar as it is.

        Returns the short commit hash. A no-op write (content unchanged)
        still commits nothing new — `git commit` refuses an empty diff, so
        callers can write on every pass without checking first.
        """
        base = (self.root / kind).resolve()
        for name in also:
            beside_path = (base / name).resolve()
            if not name or Path(name).is_absolute() or not beside_path.is_relative_to(base):
                raise ValueError(f"also: {name!r} must be a path inside {kind}/")
        path = self.root / kind / relpath
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        beside = [f"{kind}/{p}" for p in also if (self.root / kind / p).exists()]
        _run(self.root, "add", "--", f"{kind}/{relpath}", *beside)
        staged = _run(self.root, "diff", "--cached", "--name-only")
        if not staged.strip():
            return self.head()
        message = f"{kind}: {note or relpath}"
        _run(self.root, "commit", "-q", "-m", message)
        return self.head()

    def head(self) -> str:
        return _run(self.root, "rev-parse", "--short", "HEAD").strip()

    def since(self, ref_or_date: str) -> dict[str, list[Change]]:
        """Every pass since a commit ref or an ISO date, grouped by kind.

        `ref_or_date` is tried as a commit-ish first (a short hash, a tag, a
        prior `since()` cursor); anything git can't resolve is passed to
        `--since` as a date instead.
        """
        args = [f"{ref_or_date}..HEAD"]
        try:
            _run(self.root, "rev-parse", "--verify", f"{ref_or_date}^{{commit}}")
        except ReviewError:
            args = [f"--since={ref_or_date}"]
        log = _run(
            self.root,
            "log",
            *args,
            "--name-only",
            "--pretty=format:%x02%H%x1f%ad%x1f%s",
            "--date=short",
        )
        grouped: dict[str, list[Change]] = {}
        for block in log.split("\x02"):
            block = block.strip()
            if not block:
                continue
            header, *paths = block.splitlines()
            commit, date, message = header.split("\x1f")
            paths = tuple(p for p in paths if p)
            kind = paths[0].split("/", 1)[0] if paths else message.split(":", 1)[0]
            grouped.setdefault(kind, []).append(Change(commit, kind, message, date, paths))
        return grouped

    def restore(self, path: str, commit: str) -> Path:
        """Write `path` (repo-relative, `kind/relpath`) back to its content at `commit`.

        One file, no new commit — the working tree changes, the owner decides
        whether that's worth a `write()` of its own.
        """
        content = _run(self.root, "show", f"{commit}:{path}")
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
        return target
