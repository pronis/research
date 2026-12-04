#!/usr/bin/env python3
"""Export a reference setup's capabilities from S0 into ``seed/catalog/``.

``gaps.py`` needs a reference for "what a setup like this usually has". v1's
reference is the owner's own machine, read by the S0 scanners and written here:

    python seed/export_catalog.py

Two tiers, the shape ``import_curated.py`` uses. This script owns the generated
one and **wipes it on every run**, so nothing hand-written may live under
``seed/catalog/``. Why an entry matters, how load-bearing it is, and any install
step this script cannot derive belong in ``seed/catalog-notes/<kind>-<name>.md``,
which sits outside the regenerated tree and is never rewritten from a machine.

What it derives, all mechanically:

* only capability kinds a second machine could adopt — top-level skills,
  marketplace plugins, MCP servers, declared CLIs. Repos, projects, hooks and
  local models describe one machine, not a setup worth copying;
* a skill is exported only when ``seed/skills/`` actually carries it, so every
  catalog entry names something this repo can hand over;
* ``languages`` from language words in the name and description — the observable
  ``gaps.py`` weighs a user's repos against;
* ``install``/``undo`` from a per-kind template, except CLIs, where INSTALL_HINTS
  is required before an entry will be written (a CLI's package manager cannot be
  read off ``PATH``).
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pronis_research.scientist import inventory as inv  # noqa: E402

HERE = Path(__file__).resolve().parent
DEFAULT_SETUP = "alex"

# A language word in a name or description means the thing serves that language.
# Word-bounded so "javascript" never reads as Java.
_LANGUAGE_WORDS: dict[str, str] = {
    "python": "Python",
    "pyright": "Python",
    "typescript": "TypeScript",
    "javascript": "JavaScript",
    "node": "JavaScript",
    "react": "TypeScript",
    "rust": "Rust",
    "cargo": "Rust",
    "golang": "Go",
    "lua": "Lua",
    "ruby": "Ruby",
    "java": "Java",
    "shell": "Shell",
    "bash": "Shell",
}

# How each CLI is installed on a machine that lacks it, and how that is undone.
# No package manager is readable from a resolved PATH entry, so an unlisted CLI
# is skipped rather than shipped with a guess.
INSTALL_HINTS: dict[str, tuple[str, str]] = {
    "git": ("apt install git", "apt remove git"),
    "gh": ("apt install gh  # cli.github.com", "apt remove gh"),
    "uv": (
        "curl -LsSf https://astral.sh/uv/install.sh | sh",
        "rm -rf ~/.local/bin/uv ~/.local/share/uv",
    ),
    "python3": ("apt install python3", "apt remove python3"),
    "node": ("apt install nodejs", "apt remove nodejs"),
    "npm": ("apt install npm", "apt remove npm"),
    "bun": ("curl -fsSL https://bun.sh/install | bash", "rm -rf ~/.bun"),
    "docker": ("apt install docker.io", "apt remove docker.io"),
    "ollama": (
        "curl -fsSL https://ollama.com/install.sh | sh",
        "rm -rf ~/.ollama /usr/local/bin/ollama",
    ),
    "rg": ("apt install ripgrep", "apt remove ripgrep"),
    "fd": ("apt install fd-find", "apt remove fd-find"),
    "jq": ("apt install jq", "apt remove jq"),
    "tmux": ("apt install tmux", "apt remove tmux"),
    "ffmpeg": ("apt install ffmpeg", "apt remove ffmpeg"),
    "codegraph": ("npm i -g @codegraph/cli", "npm rm -g @codegraph/cli"),
    "claude": ("curl -fsSL https://claude.ai/install.sh | bash", "rm -rf ~/.local/bin/claude"),
    "cmake": ("apt install cmake", "apt remove cmake"),
    "gcc": ("apt install build-essential", "apt remove build-essential"),
    "sqlite3": ("apt install sqlite3", "apt remove sqlite3"),
    "curl": ("apt install curl", "apt remove curl"),
    "llama.cpp": (
        "build llama.cpp from source into ~/.local/bin",
        "rm the built binaries from ~/.local/bin",
    ),
}


def languages_of(text: str) -> list[str]:
    lowered = text.lower()
    found = {
        lang
        for word, lang in _LANGUAGE_WORDS.items()
        if re.search(rf"\b{re.escape(word)}\b", lowered)
    }
    return sorted(found)


def _skill_entry(entry: inv.Entry, seed_skills: Path) -> dict | None:
    if not (seed_skills / entry.name).is_dir():
        return None
    description = str(entry.detail.get("description", ""))
    return {
        "kind": "skill",
        "name": entry.name,
        "description": description,
        "languages": languages_of(f"{entry.name} {description}"),
        "config_markers": [entry.name],
        "install": f"cp -r seed/skills/{entry.name} ~/.claude/skills/{entry.name}",
        "undo": f"rm -rf ~/.claude/skills/{entry.name}",
    }


def _plugin_entry(entry: inv.Entry) -> dict:
    marketplace = entry.detail.get("marketplace", "")
    description = str(entry.detail.get("description", ""))
    target = f"{entry.name}@{marketplace}" if marketplace else entry.name
    return {
        "kind": "plugin",
        "name": entry.name,
        "description": description,
        "languages": languages_of(f"{entry.name} {description}"),
        "config_markers": [entry.name],
        "install": f"claude plugin install {target}",
        "undo": f"claude plugin uninstall {entry.name}",
    }


def _mcp_entry(entry: inv.Entry) -> dict:
    command = entry.detail.get("command", "")
    # Args are deliberately absent from S0 (they carry paths and tokens), so the
    # step names the launcher and sends the reader to that server's own README.
    launcher = f"{command} ..." if command else "..."
    return {
        "kind": "mcp_server",
        "name": entry.name,
        "description": "",
        "languages": [],
        "config_markers": [entry.name, f"mcp__{entry.name}__"],
        "install": f"claude mcp add {entry.name} -- {launcher}  # args from that server's README",
        "undo": f"claude mcp remove {entry.name}",
    }


def _cli_entry(entry: inv.Entry) -> dict | None:
    hint = INSTALL_HINTS.get(entry.name)
    if hint is None:
        return None
    install, undo = hint
    return {
        "kind": "cli",
        "name": entry.name,
        "description": "",
        "languages": languages_of(entry.name),
        "config_markers": [entry.name],
        "install": install,
        "undo": undo,
    }


def build(home: inv.Home, *, setup: str, seed_skills: Path) -> tuple[dict, list[str]]:
    """The catalog record for one reference setup, and one note per skipped entry."""
    skipped: list[str] = []
    entries: list[dict] = []

    for entry in inv.scan_skills(home.claude_dir):
        built = _skill_entry(entry, seed_skills)
        if built is None:
            skipped.append(f"skill {entry.name}: not in seed/skills, nothing to hand over")
        else:
            entries.append(built)
    for entry in inv.scan_plugins(home.claude_dir / "plugins" / "cache"):
        if entry.kind == "plugin":
            entries.append(_plugin_entry(entry))
    for entry in inv.scan_claude_config(home.claude_config):
        if entry.kind == "mcp_server":
            entries.append(_mcp_entry(entry))
    for entry in inv.scan_clis():
        built = _cli_entry(entry)
        if built is None:
            skipped.append(f"cli {entry.name}: no INSTALL_HINTS row")
        else:
            entries.append(built)

    for built in entries:
        built["setups"] = [setup]
    entries.sort(key=lambda e: (e["kind"], e["name"]))
    record = {
        "generated_at": datetime.now(UTC).isoformat(),
        "setups": [setup],
        "entries": entries,
    }
    return record, skipped


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--setup", default=DEFAULT_SETUP, help="id of the reference setup")
    parser.add_argument("--dest", type=Path, default=HERE / "catalog")
    args = parser.parse_args(argv)

    record, skipped = build(inv.Home.real(), setup=args.setup, seed_skills=HERE / "skills")

    dest = args.dest.expanduser()
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    (dest / "catalog.json").write_text(
        json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"exported {len(record['entries'])} entries for setup '{args.setup}' into {dest}")
    for line in skipped:
        print(f"  skipped {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
