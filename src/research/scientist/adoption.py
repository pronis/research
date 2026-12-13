"""S5: for every accepted item, was it actually used since it was adopted?

S0 leaves each catalog entry's ``used`` field ``"unknown"``; S3's ledger
carries the same field on every accepted decision, for the same reason —
adoption is not use. This module is what actually measures use, cheapest
evidence first: a skill's own name in a recent session transcript, an MCP
server's tool name in the same transcripts, a CLI on ``PATH`` and in shell
history, and for anything else the file S3 staged (or the repo the name
names) still existing and touched since it landed.

A recommendation nothing ever uses is a bad recommendation with no way to
learn it is wrong. ``usage_observable`` turns the findings here into the
signed nudge ``gaps.find_gaps``'s optional ``usage`` argument reads: an entry
this user adopted and never touched is ranked down, one he kept using is
ranked up — an observable like every other one S1 scores on, never a
judgement this module makes itself.

PRIVACY: a transcript is the owner's own writing. This module only ever
counts a name's occurrences and reads a matching line's own ``timestamp``
field — never the surrounding text, never stored, never reported. Transcript
files are read one line at a time, so a file many times the size of memory
this process holds is scanned exactly the same way a small one is.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .plan import Ledger

USED = "used"
NEVER_USED = "never_used"

# The signed nudge `usage_observable` hands to S1 — a bonus for something kept
# in use, a penalty for something adopted and never touched, never a verdict.
USAGE_BONUS = 1.0
USAGE_PENALTY = -1.0

WhichFn = Callable[[str], str | None]


@dataclass(frozen=True)
class Home:
    """Paths this scan reads — injectable so tests point it at a synthetic tree."""

    claude_projects: Path
    github_dir: Path
    history_paths: tuple[Path, ...]

    @classmethod
    def real(cls) -> Home:
        home = Path.home()
        return cls(
            claude_projects=home / ".claude" / "projects",
            github_dir=home / "Documents" / "GitHub",
            history_paths=(home / ".zsh_history", home / ".bash_history"),
        )


@dataclass(frozen=True)
class Evidence:
    times_seen: int = 0
    first_seen: str | None = None

    @property
    def used(self) -> bool:
        return self.times_seen > 0


@dataclass(frozen=True)
class AdoptionRecord:
    item_id: str
    kind: str
    name: str
    adopted_on: str
    used: str
    first_used: str | None = None
    times_seen: int = 0
    # Only meaningful for `never_used` — how long it has gone untouched.
    days_since_adoption: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "kind": self.kind,
            "name": self.name,
            "adopted_on": self.adopted_on,
            "used": self.used,
            "first_used": self.first_used,
            "times_seen": self.times_seen,
            "days_since_adoption": self.days_since_adoption,
        }


def _parse_at(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


# --- transcripts: a name's occurrences, streamed line by line ------------------


def _iter_transcripts(projects_dir: Path, *, since: datetime | None) -> Iterable[Path]:
    if not projects_dir.is_dir():
        return
    for path in sorted(projects_dir.glob("*/*.jsonl")):
        if since is not None:
            try:
                mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
            except OSError:
                continue
            if mtime < since:
                continue
        yield path


def _line_timestamp(line: str) -> str | None:
    """The line's own `timestamp` field — the only thing ever read back off it."""
    try:
        data = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    timestamp = data.get("timestamp")
    return str(timestamp) if timestamp else None


def scan_transcripts(
    needle: str, projects_dir: Path, *, since: datetime | None = None
) -> Evidence:
    """Stream every transcript for `needle`, one line at a time; count, never quote.

    A file whose mtime predates `since` is skipped before it is opened — usage
    before adoption does not count, and it is also what keeps this a lookup
    rather than a scan of the owner's whole history every time it runs.
    """
    if not needle:
        return Evidence()
    times_seen = 0
    first_seen: str | None = None
    for path in _iter_transcripts(projects_dir, since=since):
        try:
            handle = path.open("r", encoding="utf-8", errors="ignore")
        except OSError:
            continue
        with handle:
            for line in handle:
                if needle not in line:
                    continue
                times_seen += 1
                timestamp = _line_timestamp(line)
                if timestamp and (first_seen is None or timestamp < first_seen):
                    first_seen = timestamp
    return Evidence(times_seen=times_seen, first_seen=first_seen)


# --- shell history: was a CLI actually invoked, not just installed ------------


def _history_timestamp(line: str) -> str | None:
    """zsh's extended-history stamp (`: <epoch>:<secs>;cmd`), when present."""
    text = line.strip()
    if not text.startswith(":"):
        return None
    epoch = text[1:].split(";", 1)[0].split(":", 1)[0].strip()
    if not epoch.lstrip("-").isdigit():
        return None
    try:
        return datetime.fromtimestamp(int(epoch), tz=UTC).isoformat()
    except (OSError, OverflowError, ValueError):
        return None


def _invokes(line: str, name: str) -> bool:
    text = line.strip()
    if text.startswith(":") and ";" in text:
        text = text.split(";", 1)[1]
    parts = text.split()
    return bool(parts) and parts[0] == name


def scan_history(
    name: str, history_paths: Sequence[Path], *, since: datetime | None = None
) -> Evidence:
    """Bash/zsh history carries no timestamp on most lines, unlike a transcript's
    own `timestamp` field — so an undated line still counts as evidence, and only
    a stamp that predates `since` excludes a line.
    """
    times_seen = 0
    first_seen: str | None = None
    for path in history_paths:
        if not path.is_file():
            continue
        try:
            handle = path.open("r", encoding="utf-8", errors="ignore")
        except OSError:
            continue
        with handle:
            for line in handle:
                if not _invokes(line, name):
                    continue
                timestamp = _history_timestamp(line)
                if since is not None and timestamp is not None:
                    stamped_at = _parse_at(timestamp)
                    if stamped_at is not None and stamped_at < since:
                        continue
                times_seen += 1
                if timestamp and (first_seen is None or timestamp < first_seen):
                    first_seen = timestamp
    return Evidence(times_seen=times_seen, first_seen=first_seen)


# --- per-kind evidence, cheapest first -----------------------------------------


def _skill_evidence(name: str, home: Home, *, since: datetime | None) -> Evidence:
    return scan_transcripts(name, home.claude_projects, since=since)


def _mcp_evidence(name: str, home: Home, *, since: datetime | None) -> Evidence:
    # Tool calls are named `mcp__<server>__<tool>` in the transcript; the
    # server's own name never appears alone.
    return scan_transcripts(f"mcp__{name}__", home.claude_projects, since=since)


def _cli_evidence(
    name: str, home: Home, *, which: WhichFn, since: datetime | None
) -> Evidence:
    evidence = scan_history(name, home.history_paths, since=since)
    if evidence.used:
        return evidence
    history_readable = any(p.is_file() for p in home.history_paths)
    if not history_readable and which(name) is not None:
        # No history to check invocation against — presence on PATH is the
        # only evidence left, and weaker for it.
        return Evidence(times_seen=1)
    return Evidence()


def _file_evidence(entry: dict[str, Any], home: Home, *, since: datetime | None) -> Evidence:
    path_str = str(entry.get("staged_path") or "")
    path = Path(path_str) if path_str else home.github_dir / str(entry.get("name", ""))
    if not path.exists():
        return Evidence()
    try:
        mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
    except OSError:
        return Evidence()
    if since is not None and mtime < since:
        return Evidence()
    return Evidence(times_seen=1, first_seen=mtime.isoformat())


def _evidence_for(
    entry: dict[str, Any], home: Home, *, which: WhichFn, since: datetime | None
) -> Evidence:
    kind = str(entry.get("kind", ""))
    name = str(entry.get("name", ""))
    if kind == "skill":
        return _skill_evidence(name, home, since=since)
    if kind == "mcp_server":
        return _mcp_evidence(name, home, since=since)
    if kind == "cli":
        return _cli_evidence(name, home, which=which, since=since)
    return _file_evidence(entry, home, since=since)


# --- the pass over the ledger ---------------------------------------------------


def assess(
    ledger: Ledger,
    *,
    home: Home | None = None,
    which: WhichFn = shutil.which,
    now: datetime | None = None,
) -> list[AdoptionRecord]:
    """For every accepted decision, was it used since it was adopted?"""
    home = home or Home.real()
    now = now or datetime.now(UTC)
    records: list[AdoptionRecord] = []
    for item_id in sorted(ledger.accepted):
        entry = ledger.decisions[item_id]
        adopted_on = str(entry.get("decided_at", ""))
        since = _parse_at(adopted_on)
        evidence = _evidence_for(entry, home, which=which, since=since)
        if evidence.used:
            used, days_since = USED, None
        else:
            used = NEVER_USED
            days_since = (now - since).days if since is not None else None
        records.append(
            AdoptionRecord(
                item_id=item_id,
                kind=str(entry.get("kind", "")),
                name=str(entry.get("name", "")),
                adopted_on=adopted_on,
                used=used,
                first_used=evidence.first_seen if evidence.used else None,
                times_seen=evidence.times_seen,
                days_since_adoption=days_since,
            )
        )
    return records


def apply(ledger: Ledger, records: Sequence[AdoptionRecord]) -> None:
    """Write each record's finding back into the ledger's own decision.

    This is the one place `used` stops being S0's `"unknown"` — S3 never
    revisits a decision once made, so nothing else in the lane does this.
    """
    for record in records:
        entry = ledger.decisions.get(record.item_id)
        if entry is None:
            continue
        entry["used"] = record.used
        entry["first_used"] = record.first_used
        entry["times_seen"] = record.times_seen
        entry["days_since_adoption"] = record.days_since_adoption
    if ledger.path is not None:
        ledger.save()


def usage_observable(records: Iterable[AdoptionRecord]) -> dict[str, float]:
    """Per catalog id, the signed nudge S1's ranking reads — the observable
    this whole module exists to produce: `gaps.find_gaps(..., usage=...)`.
    """
    return {r.item_id: (USAGE_BONUS if r.used == USED else USAGE_PENALTY) for r in records}


def render_markdown(records: Sequence[AdoptionRecord]) -> str:
    lines = ["# Adoption", ""]
    if not records:
        lines += ["Nothing accepted yet.", ""]
    for record in records:
        lines.append(f"## {record.name} ({record.kind})")
        lines.append("")
        lines.append(f"Adopted: {record.adopted_on}")
        if record.used == USED:
            lines.append(f"Used: yes — first seen {record.first_used}, {record.times_seen} time(s)")
        else:
            lines.append(f"Used: never used — {record.days_since_adoption} day(s) since adoption")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="pronis-adoption")
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--md-out", default="var/adoption.md", type=Path)
    args = parser.parse_args(argv)

    ledger = Ledger.load(args.ledger)
    records = assess(ledger)
    apply(ledger, records)
    args.md_out.parent.mkdir(parents=True, exist_ok=True)
    args.md_out.write_text(render_markdown(records), encoding="utf-8")
    used = sum(1 for r in records if r.used == USED)
    print(f"{used}/{len(records)} accepted items used — {args.md_out}")
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
