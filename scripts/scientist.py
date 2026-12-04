#!/usr/bin/env python3
"""Run the scientist arc straight out of a checkout, with no install step.

The same entrypoint the `hai-scientist` console script exposes; this one only
puts `src/` on the path first, so `python3 scripts/scientist.py --scan-only`
works on a machine that has nothing set up yet — which is the machine this tool
is for.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pronis_research.scientist.__main__ import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
