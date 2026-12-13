"""`pronis-changes since <ref|date>` — what background passes did while the owner was away.

Thin CLI over `review.ReviewDir.since`, grouped by kind, for a Monday-morning read.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .review import ReviewDir


def format_changes(grouped: dict[str, list]) -> str:
    if not grouped:
        return "no changes"
    lines = []
    for kind in sorted(grouped):
        changes = grouped[kind]
        lines.append(f"{kind} ({len(changes)})")
        for change in changes:
            lines.append(f"  {change.commit}  {change.date}  {change.message}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pronis-changes")
    sub = parser.add_subparsers(dest="command", required=True)
    since = sub.add_parser("since", help="changes since a commit ref or an ISO date")
    since.add_argument("ref_or_date")
    since.add_argument("--dir", default="review", help="review directory (default: ./review)")
    args = parser.parse_args(argv)

    review = ReviewDir(Path(args.dir))
    print(format_changes(review.since(args.ref_or_date)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
