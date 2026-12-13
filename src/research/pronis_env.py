"""A copy of `env()` from the engine's `openjarvis/core/pronis.py`.

This package cannot import openjarvis. Keep it identical to that function.
"""

from __future__ import annotations

import os


def env(name: str, default: str | None = None) -> str | None:
    """`name` (a `PRONIS_X`) if set, else `default`. A variable set to "" counts as set."""
    return os.environ.get(name, default)
