"""Every environment reader asks for `PRONIS_X`; the old `HAI_X` is never read (rename plan F7b)."""

import subprocess

import pytest

from research import local, plugin, synth
from research.pronis_env import env


def test_only_the_new_name_is_read(monkeypatch):
    monkeypatch.delenv("PRONIS_X", raising=False)
    monkeypatch.setenv("HAI_X", "old")
    assert env("PRONIS_X", "d") == "d"
    monkeypatch.setenv("PRONIS_X", "")
    assert env("PRONIS_X", "d") == ""
    monkeypatch.setenv("PRONIS_X", "new")
    assert env("PRONIS_X", "d") == "new"


@pytest.fixture
def only_new(monkeypatch):
    def set_new(**names: str) -> None:
        for name, value in names.items():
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
    assert env("PRONIS_RESEARCH_MODEL") == "cloud:x"  # the test's own process is untouched
    assert captured["PRONIS_RESEARCH_MODEL"] == "any-local"  # the name the child reads first


def test_a_lent_run_drops_the_old_model_name_too(monkeypatch):
    # an older child reads only PRONIS_RESEARCH_MODEL, so the parent's must not reach it
    monkeypatch.setenv("HAI_RESEARCH_MODEL", "cloud:x")
    captured = {}

    def fake_run(argv, **kw):
        captured.update(kw["env"])
        return subprocess.CompletedProcess(argv, 0, stdout="{}", stderr="")

    monkeypatch.setattr(plugin.subprocess, "run", fake_run)
    plugin.run_lent(["x"], 1.0)
    assert "HAI_RESEARCH_MODEL" not in captured
