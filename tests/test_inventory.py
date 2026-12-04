"""S0: the machine inventory reads a synthetic tree only — never the real ~/.claude."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from pronis_research.scientist import inventory as inv


def skill_md(name: str, description: str) -> str:
    return f"---\nname: {name}\ndescription: {description}\n---\n\nDo the thing.\n"


def _home(tmp_path: Path) -> inv.Home:
    claude_dir = tmp_path / ".claude"
    return inv.Home(
        claude_dir=claude_dir,
        claude_config=tmp_path / ".claude.json",
        settings_path=claude_dir / "settings.json",
        github_dir=tmp_path / "GitHub",
        models_dir=tmp_path / "models",
    )


def fake_runner(table: dict[tuple[str, ...], subprocess.CompletedProcess]):
    def run(cmd, **kwargs):
        key = tuple(cmd)
        if key not in table:
            raise AssertionError(f"unexpected command: {cmd}")
        return table[key]

    return run


def cp(args: list[str], *, returncode: int = 0, stdout: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args, returncode, stdout=stdout, stderr="")


# --- ~/.claude/skills -------------------------------------------------------


def test_skills_scan_parses_valid_and_marks_invalid_without_raising(tmp_path: Path):
    root = tmp_path / "skills"
    good = root / "commit-work"
    good.mkdir(parents=True)
    (good / "SKILL.md").write_text(skill_md("commit-work", "Commit work"), encoding="utf-8")
    bad = root / "broken"
    bad.mkdir()
    (bad / "SKILL.md").write_text(
        "---\nname: broken\n---\nno description field\n", encoding="utf-8"
    )

    entries = inv.scan_skills(root.parent)

    by_name = {e.name: e for e in entries}
    assert by_name["commit-work"].kind == "skill"
    assert by_name["commit-work"].detail["valid"] is True
    assert by_name["broken"].detail["valid"] is False
    assert all(e.used == "unknown" for e in entries)


def test_skills_scan_missing_dir_is_skipped(tmp_path: Path):
    assert inv.scan_skills(tmp_path / "nope") == []


# --- ~/.claude/plugins/cache -------------------------------------------------


def test_plugins_scan_finds_plugin_skill_and_agent(tmp_path: Path):
    cache = tmp_path / "cache"
    version_dir = cache / "acme-market" / "acme-plugin" / "1.0.0"
    manifest_dir = version_dir / ".claude-plugin"
    manifest_dir.mkdir(parents=True)
    (manifest_dir / "plugin.json").write_text(
        json.dumps({"name": "acme-plugin", "description": "does acme things"}), encoding="utf-8"
    )
    skill_dir = version_dir / "skills" / "acme-skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(skill_md("acme-skill", "An acme skill"), encoding="utf-8")
    agents_dir = version_dir / "agents"
    agents_dir.mkdir()
    (agents_dir / "acme-reviewer.md").write_text("# reviewer", encoding="utf-8")

    entries = inv.scan_plugins(cache)

    kinds = {e.kind: e for e in entries}
    assert kinds["plugin"].name == "acme-plugin"
    assert kinds["plugin"].detail["marketplace"] == "acme-market"
    assert kinds["skill"].name == "acme-skill"
    assert kinds["agent"].name == "acme-reviewer"


def test_plugins_scan_picks_the_most_recently_written_version(tmp_path: Path):
    cache = tmp_path / "cache"
    plugin_dir = cache / "mkt" / "p"
    old, new = plugin_dir / "0.1.0", plugin_dir / "0.2.0"
    for version_dir, name in ((old, "old"), (new, "new")):
        manifest_dir = version_dir / ".claude-plugin"
        manifest_dir.mkdir(parents=True)
        (manifest_dir / "plugin.json").write_text(json.dumps({"name": name}), encoding="utf-8")
    old_stat = (old / ".claude-plugin" / "plugin.json").stat()
    import os

    os.utime(old / ".claude-plugin" / "plugin.json", (old_stat.st_atime, old_stat.st_mtime - 1000))

    entries = inv.scan_plugins(cache)

    plugins = [e for e in entries if e.kind == "plugin"]
    assert len(plugins) == 1
    assert plugins[0].name == "new"


def test_plugins_scan_missing_dir_is_skipped(tmp_path: Path):
    assert inv.scan_plugins(tmp_path / "nope") == []


# --- ~/.claude.json -----------------------------------------------------------


def test_claude_config_scan_lists_servers_and_projects_without_secrets(tmp_path: Path):
    config = tmp_path / ".claude.json"
    config.write_text(
        json.dumps(
            {
                "userID": "leak-user-12345",
                "machineID": "leak-machine-67890",
                "mcpServers": {
                    "playwright": {
                        "type": "stdio",
                        "command": "npx",
                        "args": ["-y", "@playwright/mcp"],
                        "env": {"API_TOKEN": "super-secret-token"},
                    }
                },
                "projects": {
                    "/home/x/proj": {
                        "mcpServers": {"local": {}},
                        "enabledMcpjsonServers": ["local"],
                        "allowedTools": ["Bash(git *)"],
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    entries = inv.scan_claude_config(config)
    serialized = json.dumps([e.to_dict() for e in entries])

    assert "leak-user-12345" not in serialized
    assert "leak-machine-67890" not in serialized
    assert "super-secret-token" not in serialized

    by_kind = {e.kind: e for e in entries}
    assert by_kind["mcp_server"].name == "playwright"
    assert by_kind["mcp_server"].detail == {"type": "stdio", "command": "npx"}
    assert by_kind["claude_project"].name == "/home/x/proj"
    assert by_kind["claude_project"].detail["allowed_tools"] == ["Bash(git *)"]


def test_claude_config_missing_file_is_skipped(tmp_path: Path):
    assert inv.scan_claude_config(tmp_path / "nope.json") == []


# --- ~/.claude/settings.json ---------------------------------------------------


def test_hooks_scan_lists_commands_by_event(tmp_path: Path):
    settings = tmp_path / "settings.json"
    settings.write_text(
        json.dumps(
            {
                "hooks": {
                    "Stop": [{"hooks": [{"type": "command", "command": "notify.sh"}]}],
                }
            }
        ),
        encoding="utf-8",
    )

    entries = inv.scan_hooks(settings)

    assert len(entries) == 1
    assert entries[0].kind == "hook"
    assert entries[0].name == "Stop"
    assert entries[0].detail["command"] == "notify.sh"


def test_hooks_scan_missing_file_is_skipped(tmp_path: Path):
    assert inv.scan_hooks(tmp_path / "nope.json") == []


# --- CLIs, npm, bun, ollama, llama.cpp: injected which/runner ------------------


def test_clis_scan_uses_declared_list_over_which(tmp_path: Path):
    which = {"git": "/usr/bin/git"}.get
    entries = inv.scan_clis(["git", "not-a-real-cli"], which=which)
    assert [e.name for e in entries] == ["git"]
    assert entries[0].source == "/usr/bin/git"


def test_npm_global_scan_skipped_when_npm_absent():
    assert inv.scan_npm_global(which=lambda name: None) == []


def test_npm_global_scan_parses_dependencies():
    runner = fake_runner(
        {
            ("/usr/bin/npm", "ls", "-g", "--depth=0", "--json"): cp(
                [], stdout=json.dumps({"dependencies": {"task-master-ai": {"version": "0.18.0"}}})
            )
        }
    )
    entries = inv.scan_npm_global(
        which=lambda name: "/usr/bin/npm" if name == "npm" else None, runner=runner
    )
    assert entries[0].name == "task-master-ai"
    assert entries[0].detail["version"] == "0.18.0"


def test_npm_global_scan_skipped_on_nonzero_exit():
    runner = fake_runner(
        {
            ("/usr/bin/npm", "ls", "-g", "--depth=0", "--json"): cp(
                [], returncode=1, stdout="npm ERR! code ELSPROBLEMS"
            )
        }
    )
    entries = inv.scan_npm_global(
        which=lambda name: "/usr/bin/npm" if name == "npm" else None, runner=runner
    )
    assert entries == []


def test_npm_global_scan_skipped_on_malformed_json():
    runner = fake_runner(
        {("/usr/bin/npm", "ls", "-g", "--depth=0", "--json"): cp([], stdout="not json")}
    )
    entries = inv.scan_npm_global(
        which=lambda name: "/usr/bin/npm" if name == "npm" else None, runner=runner
    )
    assert entries == []


def test_bun_global_scan_skipped_when_bun_absent():
    assert inv.scan_bun_global(which=lambda name: None) == []


def test_bun_global_scan_skipped_on_nonzero_exit():
    runner = fake_runner({("/usr/bin/bun", "pm", "ls", "-g"): cp([], returncode=1)})
    entries = inv.scan_bun_global(
        which=lambda name: "/usr/bin/bun" if name == "bun" else None, runner=runner
    )
    assert entries == []


def test_bun_global_scan_parses_tree_output():
    stdout = "/home/x/.bun/install/global node_modules (1 package)\n├── some-pkg@1.2.3\n"
    runner = fake_runner({("/usr/bin/bun", "pm", "ls", "-g"): cp([], stdout=stdout)})
    entries = inv.scan_bun_global(
        which=lambda name: "/usr/bin/bun" if name == "bun" else None, runner=runner
    )
    assert entries[0].name == "some-pkg"
    assert entries[0].detail["version"] == "1.2.3"


def test_ollama_scan_skipped_when_absent():
    assert inv.scan_ollama(which=lambda name: None) == []


def test_ollama_scan_skipped_when_server_down():
    runner = fake_runner({("/usr/local/bin/ollama", "list"): cp([], returncode=1, stdout="")})
    entries = inv.scan_ollama(
        which=lambda name: "/usr/local/bin/ollama" if name == "ollama" else None, runner=runner
    )
    assert entries == []


def test_ollama_scan_parses_model_names():
    stdout = "NAME\tID\tSIZE\tMODIFIED\nqwen3:0.6b\tabc123\t500MB\t1 day ago\n"
    runner = fake_runner({("/usr/local/bin/ollama", "list"): cp([], stdout=stdout)})
    entries = inv.scan_ollama(
        which=lambda name: "/usr/local/bin/ollama" if name == "ollama" else None, runner=runner
    )
    assert entries[0].name == "qwen3:0.6b"


def test_llama_cpp_scan_skipped_when_absent(tmp_path: Path):
    assert inv.scan_llama_cpp(tmp_path / "models", which=lambda name: None) == []


def test_llama_cpp_scan_finds_binary_and_gguf(tmp_path: Path):
    models = tmp_path / "models"
    models.mkdir()
    (models / "qwen3-0.6b.gguf").write_bytes(b"")
    entries = inv.scan_llama_cpp(
        models, which=lambda name: "/usr/local/bin/llama-server" if name == "llama-server" else None
    )
    kinds = {e.kind: e for e in entries}
    assert kinds["cli"].source == "/usr/local/bin/llama-server"
    assert kinds["local_model"].name == "qwen3-0.6b.gguf"


# --- git repos ------------------------------------------------------------


def test_git_repos_scan_reports_language_and_last_commit(tmp_path: Path):
    github = tmp_path / "GitHub"
    repo = github / "some-repo"
    (repo / ".git").mkdir(parents=True)
    (repo / "main.py").write_text("print(1)\n", encoding="utf-8")
    (repo / "helper.py").write_text("print(2)\n", encoding="utf-8")
    (repo / "README.md").write_text("hi\n", encoding="utf-8")
    runner = fake_runner(
        {
            ("git", "-C", str(repo), "log", "-1", "--format=%cI"): cp(
                [], stdout="2026-09-01T00:00:00+00:00\n"
            ),
        }
    )

    entries = inv.scan_git_repos(github, runner=runner)

    assert len(entries) == 1
    assert entries[0].detail["primary_language"] == "Python"
    assert entries[0].detail["last_commit"] == "2026-09-01T00:00:00+00:00"


def test_git_repos_scan_ignores_non_git_dirs(tmp_path: Path):
    github = tmp_path / "GitHub"
    (github / "not-a-repo").mkdir(parents=True)
    assert inv.scan_git_repos(github) == []


def test_git_repos_scan_missing_dir_is_skipped(tmp_path: Path):
    assert inv.scan_git_repos(tmp_path / "nope") == []


# --- full scan: missing sources skip cleanly, no secrets anywhere -------------


def test_full_scan_over_missing_sources_never_raises(tmp_path: Path):
    home = _home(tmp_path)  # nothing exists under tmp_path at all
    entries = inv.scan(home, which=lambda name: None, runner=fake_runner({}))
    assert entries == []


def test_full_scan_record_contains_no_secret_identifiers(tmp_path: Path):
    home = _home(tmp_path)
    home.claude_dir.mkdir(parents=True)
    home.claude_config.write_text(
        json.dumps(
            {"userID": "u-secret", "machineID": "m-secret", "mcpServers": {}, "projects": {}}
        ),
        encoding="utf-8",
    )
    entries = inv.scan(home, which=lambda name: None, runner=fake_runner({}))
    record = inv.to_record(entries, generated_at="2026-09-06T00:00:00+00:00")
    serialized = json.dumps(record)
    assert "u-secret" not in serialized
    assert "m-secret" not in serialized
    assert "userID" not in serialized
    assert "machineID" not in serialized


def test_render_markdown_groups_by_kind():
    record = inv.to_record(
        [inv.Entry(kind="cli", name="git", source="/usr/bin/git")],
        generated_at="2026-09-06T00:00:00+00:00",
    )
    page = inv.render_markdown(record)
    assert "## cli (1)" in page
    assert "git" in page
    assert "used: unknown" in page


def test_write_record_emits_json_and_markdown(tmp_path: Path):
    record = inv.to_record([inv.Entry(kind="cli", name="git", source="/usr/bin/git")])
    json_path, md_path = tmp_path / "out" / "inventory.json", tmp_path / "out" / "inventory.md"

    inv.write_record(record, json_path, md_path)

    assert json.loads(json_path.read_text(encoding="utf-8"))["entries"][0]["name"] == "git"
    assert "cli" in md_path.read_text(encoding="utf-8")
