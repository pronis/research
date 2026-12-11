"""Every `HAI_X` reader also takes `PRONIS_X`, the new name first (rename plan F2, R3b)."""

import re
import subprocess
from pathlib import Path

import pytest

from research import local, plugin, synth
from research.pronis_env import env

ROOT = Path(__file__).resolve().parent.parent
# The helper's own file names the variables it is asked for; nothing else may read one raw.
FILES = [*ROOT.joinpath("src").rglob("*.py"), *ROOT.glob("scripts/*")]
SOURCES = [p for p in FILES if p.is_file() and p.name != "pronis_env.py"]
RAW_PY = re.compile(
    r"""(environ(\.get)?\(?\[?\s*|getenv\(\s*|\.get\(\s*)["']HAI_"""
    r"""|["']HAI_\w+["']\s+in\s+os\.environ"""
)
SHELL = re.compile(r"\$\{?HAI_(\w+)")


def raw_readers() -> list[str]:
    found = []
    for path in SOURCES:
        for number, line in enumerate(path.read_text().splitlines(), 1):
            if path.suffix == ".py" and RAW_PY.search(line):
                found.append(f"{path.relative_to(ROOT)}:{number}")
            for match in SHELL.finditer(line) if path.suffix != ".py" else ():
                if f"PRONIS_{match.group(1)}" not in line:
                    found.append(f"{path.relative_to(ROOT)}:{number}")
    return found


def test_no_reader_takes_the_old_name_alone():
    assert len(SOURCES) > 10, SOURCES
    assert raw_readers() == []


def test_the_new_name_wins_then_the_old_then_the_default(monkeypatch):
    monkeypatch.delenv("PRONIS_X", raising=False)
    monkeypatch.delenv("HAI_X", raising=False)
    assert env("HAI_X", "d") == "d"
    monkeypatch.setenv("HAI_X", "old")
    assert env("HAI_X", "d") == "old"
    monkeypatch.setenv("PRONIS_X", "")
    assert env("HAI_X", "d") == ""
    monkeypatch.setenv("PRONIS_X", "new")
    assert env("HAI_X", "d") == "new"


@pytest.fixture
def only_new(monkeypatch):
    def set_new(**names: str) -> None:
        for name, value in names.items():
            monkeypatch.delenv(f"HAI_{name}", raising=False)
            monkeypatch.setenv(f"PRONIS_{name}", value)
    return set_new


def test_per_site_reads_the_new_name(only_new):
    only_new(RESEARCH_PER_SITE="5")
    assert synth.resolve_per_site() == 5


def test_the_vault_reads_the_new_name(only_new, tmp_path):
    only_new(RESEARCH_VAULT=str(tmp_path))
    assert local._vault_root() == tmp_path


def test_a_lent_run_drops_the_new_names_too(only_new, monkeypatch):
    # the child reads PRONIS_ first, so a parent's new names must not outvote the lent run
    only_new(RESEARCH_ESCALATE="reason", RESEARCH_MODEL="cloud:x")
    captured = {}

    def fake_run(argv, **kw):
        captured.update(kw["env"])
        return subprocess.CompletedProcess(argv, 0, stdout="{}", stderr="")

    monkeypatch.setattr(plugin.subprocess, "run", fake_run)
    plugin.run_lent(["x"], 1.0)
    assert not [k for k in captured if k.endswith("RESEARCH_ESCALATE")]
    assert env("HAI_RESEARCH_MODEL") == "cloud:x"  # the test's own process is untouched
    assert captured["PRONIS_RESEARCH_MODEL"] == "any-local"  # the name the child reads first


def test_a_lent_run_drops_the_old_model_name_too(monkeypatch):
    # an older child reads only HAI_RESEARCH_MODEL, so the parent's must not reach it
    monkeypatch.setenv("HAI_RESEARCH_MODEL", "cloud:x")
    captured = {}

    def fake_run(argv, **kw):
        captured.update(kw["env"])
        return subprocess.CompletedProcess(argv, 0, stdout="{}", stderr="")

    monkeypatch.setattr(plugin.subprocess, "run", fake_run)
    plugin.run_lent(["x"], 1.0)
    assert "HAI_RESEARCH_MODEL" not in captured
