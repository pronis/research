"""No tracked file says `hai` (the old name) outside a short list with reasons (rename plan F7b)."""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# `hai` as a word or a prefix (`hai-x`, `HAI_X`); `Haiku`, `hailed` and `Hainiu` are other words.
OLD = re.compile(r"(?<![a-z])hai(?![a-z])", re.IGNORECASE)

ALLOWED = {
    "tests/test_no_old_name.py": "names the pattern it looks for",
    "BATCH.md": "the batch log: history",
    "PROGRESS.md": "the progress log: history",
    "src/research/learn.py": "the `hai:` key of skills already drafted on boxes",
    "src/research/plugin.py": "LENT_DROPPED_ENV keeps both spellings (a strip list never narrows)",
    "src/research/synth.py": "its header guard drops both spellings (a refusing check)",
    "tests/test_synth.py": "sends the old spelling to show the guard drops it",
    "tests/test_pronis_env_readers.py": "sends the old spelling to show a lent run drops it",
    "src/research/local.py": "`.hai-shared` stays in the skip list for a box not yet moved",
    "tests/test_local.py": "tests that the skip list holds both names of the shared folder",
}


def tracked() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    return [name for name in out.split("\0") if name]


def test_nothing_outside_the_list_says_hai():
    files = tracked()
    assert len(files) > 50, files
    found = []
    for name in files:
        path = ROOT / name
        if OLD.search(name):
            found.append(f"{name} (the file name)")
        if name in ALLOWED or not path.is_file() or path.is_symlink():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if OLD.search(line):
                found.append(f"{name}:{number}")
    assert found == []


def test_every_allowed_path_still_says_hai():
    for name, reason in ALLOWED.items():
        if name == "tests/test_no_old_name.py":
            continue
        text = (ROOT / name).read_text(encoding="utf-8")
        assert OLD.search(text), f"{name} is clean: drop it ({reason})"
