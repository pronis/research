"""Research on Windows, where Python has no ``fcntl``: it loads, and a save still takes a lock."""

from __future__ import annotations

import json
import subprocess
import sys

# ``fcntl`` is hidden and ``msvcrt`` faked in a process of its own, before research loads.
ON_WINDOWS = """
import json, os, subprocess, sys, types  # subprocess first: it too picks its system by msvcrt
from pathlib import Path

calls = []
msvcrt = types.ModuleType("msvcrt")
msvcrt.LK_LOCK, msvcrt.LK_UNLCK = 1, 0
msvcrt.locking = lambda fd, mode, n: calls.append([mode, os.lseek(fd, 0, os.SEEK_CUR), n])
sys.modules["fcntl"], sys.modules["msvcrt"] = None, msvcrt

import research.cli
from research.rating import ratings_path, save

for _ in range(2):
    save(Path(sys.argv[1]), "page", [], [])
print(json.dumps([calls, ratings_path(Path(sys.argv[1]), "page").exists()]))
"""


def test_research_loads_and_saves_ratings_without_fcntl(tmp_path):
    run = subprocess.run(
        [sys.executable, "-c", ON_WINDOWS, str(tmp_path)], capture_output=True, text=True
    )
    assert run.returncode == 0, run.stderr
    # each save locks the file's first byte, then unlocks that same byte
    assert json.loads(run.stdout) == [[[1, 0, 1], [0, 0, 1]] * 2, True]
