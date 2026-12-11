"""The system's display name, read once from `<hai-os root>/NAME`.

The root is found as `local._hai_root` finds it: `PRONIS_RESEARCH_HAI_ROOT`, else three levels up.
"""

from pathlib import Path

from .pronis_env import env

_ROOT = env("PRONIS_RESEARCH_HAI_ROOT") or Path(__file__).resolve().parents[3]
_FILE = Path(_ROOT) / "NAME"

NAME = _FILE.read_text(encoding="utf-8").strip()
if not NAME:
    raise RuntimeError(f"{_FILE} is empty: it holds the system's display name")
