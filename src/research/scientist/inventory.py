"""S0: read what is installed and configured on this machine into one record.

Sources: `~/.claude/skills/` (the owner's skill library, parsed with
`skills.validate_skill_md` — never a second parser), `~/.claude/plugins/cache/`
(marketplace plugins, each carrying its own skills and agents), `~/.claude.json`
(top-level `mcpServers` plus the per-project `mcpServers`/`enabledMcpjsonServers`/
`allowedTools`), `~/.claude/settings.json` (hooks), CLIs on `PATH`, global
npm/bun packages, git repos under `~/Documents/GitHub`, and local models
(`ollama list`, llama.cpp). A source that is absent is skipped and recorded as
such by simply contributing no entries — never an exception.

Every entry's `used` field is left `"unknown"` here; S5 is the consumer that
measures actual use and fills it in.

Supersedes the parked "Memoryfield seed: code-capability catalog" queue entry —
same scan, one module, aimed at this record instead of a second one.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from research.skills import LibraryError, validate_skill_md

# Never let either identifier leave this process (privacy, non-negotiable).
_SECRET_KEYS = frozenset({"userID", "machineID"})
# An MCP server's config can carry tokens in `env` and paths/flags in `args`;
# only the shape-level fields are worth recording.
_MCP_SERVER_FIELDS = ("type", "command")

# CLIs worth naming for the composition's build — resolved with shutil.which over this
# declared list, never a PATH dump.
DECLARED_CLIS: tuple[str, ...] = (
    "git",
    "gh",
    "uv",
    "python3",
    "node",
    "npm",
    "bun",
    "docker",
    "ollama",
    "rg",
    "fd",
    "jq",
    "tmux",
    "ffmpeg",
    "codegraph",
    "claude",
    "cmake",
    "gcc",
    "sqlite3",
    "curl",
)

_LANGUAGE_BY_EXTENSION: dict[str, str] = {
    ".py": "Python",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".go": "Go",
    ".rs": "Rust",
    ".rb": "Ruby",
    ".java": "Java",
    ".c": "C",
    ".h": "C",
    ".cpp": "C++",
    ".cc": "C++",
    ".hpp": "C++",
    ".sh": "Shell",
    ".lua": "Lua",
}

WhichFn = Callable[[str], str | None]
RunnerFn = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class Entry:
    kind: str
    name: str
    source: str
    detail: dict[str, Any] = field(default_factory=dict)
    used: str = "unknown"

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "name": self.name,
            "source": self.source,
            "detail": self.detail,
            "used": self.used,
        }


@dataclass(frozen=True)
class Home:
    """Paths this scan reads — injectable so tests point it at a synthetic tree."""

    claude_dir: Path
    claude_config: Path
    settings_path: Path
    github_dir: Path
    models_dir: Path

    @classmethod
    def real(cls) -> Home:
        home = Path.home()
        return cls(
            claude_dir=home / ".claude",
            claude_config=home / ".claude.json",
            settings_path=home / ".claude" / "settings.json",
            github_dir=home / "Documents" / "GitHub",
            models_dir=home / "Documents" / "models",
        )


def _skill_entry(child: Path, md: Path, *, source: str) -> Entry:
    raw = md.read_text(encoding="utf-8")
    try:
        manifest = validate_skill_md(raw)
    except LibraryError as exc:
        return Entry(
            kind="skill", name=child.name, source=source, detail={"valid": False, "error": str(exc)}
        )
    return Entry(
        kind="skill",
        name=manifest.name,
        source=source,
        detail={"valid": True, "description": manifest.description},
    )


def scan_skills(claude_dir: Path) -> list[Entry]:
    root = claude_dir / "skills"
    if not root.is_dir():
        return []
    entries = []
    for child in sorted(p for p in root.iterdir() if p.is_dir()):
        md = child / "SKILL.md"
        if md.is_file():
            entries.append(_skill_entry(child, md, source=f"~/.claude/skills/{child.name}"))
    return entries


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def _latest_version_dir(plugin_dir: Path) -> Path | None:
    """The version whose manifest was written most recently — no assumption of semver."""
    candidates = [p for p in plugin_dir.iterdir() if p.is_dir()]
    if not candidates:
        return None

    def sort_key(p: Path) -> float:
        manifest = p / ".claude-plugin" / "plugin.json"
        return (manifest if manifest.is_file() else p).stat().st_mtime

    return max(candidates, key=sort_key)


def scan_plugins(cache_dir: Path) -> list[Entry]:
    if not cache_dir.is_dir():
        return []
    entries: list[Entry] = []
    for marketplace in sorted(p for p in cache_dir.iterdir() if p.is_dir()):
        for plugin_dir in sorted(p for p in marketplace.iterdir() if p.is_dir()):
            version_dir = _latest_version_dir(plugin_dir)
            if version_dir is None:
                continue
            manifest = _read_json(version_dir / ".claude-plugin" / "plugin.json")
            plugin_source = f"{marketplace.name}/{plugin_dir.name}@{version_dir.name}"
            entries.append(
                Entry(
                    kind="plugin",
                    name=manifest.get("name", plugin_dir.name),
                    source=plugin_source,
                    detail={
                        "marketplace": marketplace.name,
                        "version": version_dir.name,
                        "description": manifest.get("description", ""),
                    },
                )
            )
            skills_dir = version_dir / "skills"
            if skills_dir.is_dir():
                for child in sorted(p for p in skills_dir.iterdir() if p.is_dir()):
                    md = child / "SKILL.md"
                    if md.is_file():
                        entries.append(
                            _skill_entry(child, md, source=f"{plugin_source}/skills/{child.name}")
                        )
            agents_dir = version_dir / "agents"
            if agents_dir.is_dir():
                for md in sorted(agents_dir.glob("*.md")):
                    entries.append(
                        Entry(
                            kind="agent", name=md.stem, source=f"{plugin_source}/agents/{md.name}"
                        )
                    )
    return entries


def scan_claude_config(config_path: Path) -> list[Entry]:
    if not config_path.is_file():
        return []
    data = _read_json(config_path)
    entries: list[Entry] = []
    for name, cfg in (data.get("mcpServers") or {}).items():
        detail = {k: cfg[k] for k in _MCP_SERVER_FIELDS if isinstance(cfg, dict) and k in cfg}
        entries.append(
            Entry(kind="mcp_server", name=name, source="~/.claude.json#mcpServers", detail=detail)
        )
    for path, cfg in (data.get("projects") or {}).items():
        if not isinstance(cfg, dict):
            continue
        detail = {
            "mcp_servers": sorted((cfg.get("mcpServers") or {}).keys()),
            "enabled_mcpjson_servers": list(cfg.get("enabledMcpjsonServers") or []),
            "allowed_tools": list(cfg.get("allowedTools") or []),
        }
        entries.append(
            Entry(kind="claude_project", name=path, source="~/.claude.json#projects", detail=detail)
        )
    return entries


def scan_hooks(settings_path: Path) -> list[Entry]:
    if not settings_path.is_file():
        return []
    data = _read_json(settings_path)
    entries: list[Entry] = []
    for event, groups in (data.get("hooks") or {}).items():
        if not isinstance(groups, list):
            continue
        for group in groups:
            for hook in group.get("hooks", []) if isinstance(group, dict) else []:
                entries.append(
                    Entry(
                        kind="hook",
                        name=event,
                        source="~/.claude/settings.json#hooks",
                        detail={"command": hook.get("command", "")},
                    )
                )
    return entries


def scan_clis(
    declared: Sequence[str] = DECLARED_CLIS, *, which: WhichFn = shutil.which
) -> list[Entry]:
    entries = []
    for name in declared:
        path = which(name)
        if path:
            entries.append(Entry(kind="cli", name=name, source=path))
    return entries


def scan_npm_global(
    *, which: WhichFn = shutil.which, runner: RunnerFn = subprocess.run
) -> list[Entry]:
    npm = which("npm")
    if not npm:
        return []
    try:
        proc = runner(
            [npm, "ls", "-g", "--depth=0", "--json"], capture_output=True, text=True, timeout=15
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if proc.returncode != 0:
        return []
    try:
        data = json.loads(proc.stdout) if proc.stdout else {}
    except json.JSONDecodeError:
        return []
    deps = data.get("dependencies") or {}
    return [
        Entry(
            kind="npm_package",
            name=name,
            source="npm ls -g",
            detail={"version": (info or {}).get("version", "")},
        )
        for name, info in deps.items()
    ]


_BUN_LINE = ("├──", "└──")


def scan_bun_global(
    *, which: WhichFn = shutil.which, runner: RunnerFn = subprocess.run
) -> list[Entry]:
    bun = which("bun")
    if not bun:
        return []
    try:
        proc = runner([bun, "pm", "ls", "-g"], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return []
    if proc.returncode != 0:
        return []
    entries = []
    for line in proc.stdout.splitlines():
        text = line.strip()
        if not text.startswith(_BUN_LINE) or "@" not in text:
            continue
        for prefix in _BUN_LINE:
            text = text.removeprefix(prefix)
        name, _, version = text.strip().rpartition("@")
        if name:
            entries.append(
                Entry(
                    kind="bun_package",
                    name=name,
                    source="bun pm ls -g",
                    detail={"version": version},
                )
            )
    return entries


def _primary_language(repo: Path) -> str | None:
    counts: dict[str, int] = {}
    for path in repo.rglob("*"):
        if ".git" in path.parts or not path.is_file():
            continue
        lang = _LANGUAGE_BY_EXTENSION.get(path.suffix)
        if lang:
            counts[lang] = counts.get(lang, 0) + 1
    return max(counts, key=counts.get) if counts else None


def _last_commit_date(repo: Path, *, runner: RunnerFn) -> str | None:
    try:
        proc = runner(
            ["git", "-C", str(repo), "log", "-1", "--format=%cI"],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


def scan_git_repos(github_dir: Path, *, runner: RunnerFn = subprocess.run) -> list[Entry]:
    if not github_dir.is_dir():
        return []
    entries = []
    for repo in sorted(p for p in github_dir.iterdir() if p.is_dir() and (p / ".git").exists()):
        entries.append(
            Entry(
                kind="git_repo",
                name=repo.name,
                source=str(repo),
                detail={
                    "primary_language": _primary_language(repo),
                    "last_commit": _last_commit_date(repo, runner=runner),
                },
            )
        )
    return entries


def scan_ollama(*, which: WhichFn = shutil.which, runner: RunnerFn = subprocess.run) -> list[Entry]:
    ollama = which("ollama")
    if not ollama:
        return []
    try:
        proc = runner([ollama, "list"], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return []
    if proc.returncode != 0:
        return []
    lines = proc.stdout.strip().splitlines()[1:]
    entries = []
    for line in lines:
        parts = line.split()
        if parts:
            entries.append(Entry(kind="local_model", name=parts[0], source="ollama list"))
    return entries


def scan_llama_cpp(models_dir: Path, *, which: WhichFn = shutil.which) -> list[Entry]:
    entries = []
    binary = which("llama-server") or which("llama-cli")
    if binary:
        entries.append(Entry(kind="cli", name="llama.cpp", source=binary))
    if models_dir.is_dir():
        for gguf in sorted(models_dir.glob("*.gguf")):
            entries.append(Entry(kind="local_model", name=gguf.name, source=str(gguf)))
    return entries


def scan(
    home: Home | None = None,
    *,
    which: WhichFn = shutil.which,
    runner: RunnerFn = subprocess.run,
) -> list[Entry]:
    home = home or Home.real()
    entries: list[Entry] = []
    entries += scan_skills(home.claude_dir)
    entries += scan_plugins(home.claude_dir / "plugins" / "cache")
    entries += scan_claude_config(home.claude_config)
    entries += scan_hooks(home.settings_path)
    entries += scan_clis(which=which)
    entries += scan_npm_global(which=which, runner=runner)
    entries += scan_bun_global(which=which, runner=runner)
    entries += scan_git_repos(home.github_dir, runner=runner)
    entries += scan_ollama(which=which, runner=runner)
    entries += scan_llama_cpp(home.models_dir, which=which)
    return entries


def to_record(entries: list[Entry], *, generated_at: str | None = None) -> dict[str, Any]:
    return {
        "generated_at": generated_at or datetime.now(UTC).isoformat(),
        "entries": [e.to_dict() for e in entries],
    }


def render_markdown(record: dict[str, Any]) -> str:
    by_kind: dict[str, list[dict]] = {}
    for entry in record["entries"]:
        by_kind.setdefault(entry["kind"], []).append(entry)
    lines = ["# Machine inventory", "", f"Generated: {record['generated_at']}", ""]
    for kind in sorted(by_kind):
        group = sorted(by_kind[kind], key=lambda e: e["name"])
        lines.append(f"## {kind} ({len(group)})")
        lines.append("")
        for entry in group:
            lines.append(f"- **{entry['name']}** — `{entry['source']}` (used: {entry['used']})")
        lines.append("")
    return "\n".join(lines)


def write_record(record: dict[str, Any], json_path: Path, md_path: Path) -> None:
    json_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(record), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="pronis-inventory")
    parser.add_argument("--json-out", default="var/inventory.json", type=Path)
    parser.add_argument("--md-out", default="var/inventory.md", type=Path)
    args = parser.parse_args(argv)

    record = to_record(scan())
    write_record(record, args.json_out, args.md_out)
    print(f"wrote {len(record['entries'])} entries to {args.json_out} and {args.md_out}")
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
