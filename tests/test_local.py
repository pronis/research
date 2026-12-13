"""The local readers: code, documents and the vault, on temp trees."""

from __future__ import annotations

import pytest

from research import local, synth
from research.taint import LOCAL

# Trimmed from a real `codegraph explore --path context --max-files 2 ...` run.
CODEGRAPH_SAMPLE = """**Exploration: ledger cap escalation**

Found 24 symbols across 1 file.

**Source Code**

> The code below is the **verbatim, current on-disk source** of these files.

**`src/ledger.py`** — Ledger(class), Caps(class)

```python
189\t@dataclass(frozen=True)
190\tclass Caps:
191\t    per_day_usd: float
192\t
193\t
194\tclass Ledger:
395\t        gives it back with `release` once the call is written
396\t        \"\"\"
```

... (output truncated to budget)
"""

QUESTION = "how does the zebrafish ledger escalate"


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_excerpt_chars_mirror_synth():
    assert local.EXCERPT_CHARS == synth.SOURCE_CHARS


def test_unknown_place_raises(tmp_path):
    with pytest.raises(ValueError):
        local.read_local("web", QUESTION, max_sources=3, roots={"web": tmp_path})


def test_no_keywords_returns_nothing(tmp_path):
    _write(tmp_path / "surface" / "a.py", "zebrafish\n")
    assert local.read_local("code", "what is it?", max_sources=3, roots={"code": tmp_path}) == []


def test_missing_root_is_an_error(tmp_path):
    with pytest.raises(local.LocalError):
        local.read_local("docs", QUESTION, max_sources=3, roots={"docs": tmp_path / "nope"})


def test_code_rg_returns_best_match_first(tmp_path):
    _write(tmp_path / "surface" / "weak.py", "zebrafish = 1\n")
    strong = _write(tmp_path / "surface" / "strong.py", "def ledger():\n    zebrafish = escalate\n")
    _write(tmp_path / "surface" / "node_modules" / "skip.py", "zebrafish ledger escalate\n")
    pages = local.read_local("code", QUESTION, max_sources=5, roots={"code": tmp_path})
    assert [p.url for p in pages][0] == f"file://{strong}"
    assert len(pages) == 2 and all(p.taint == LOCAL for p in pages)


def test_code_parses_codegraph_output(tmp_path, monkeypatch):
    _write(tmp_path / "context" / ".codegraph" / "x", "")
    src = _write(tmp_path / "context" / "src" / "ledger.py", "x\n")
    monkeypatch.setattr(local.shutil, "which", lambda n: f"/bin/{n}")
    calls = []

    def fake(cmd):
        calls.append(cmd)
        return CODEGRAPH_SAMPLE if cmd[0].endswith("codegraph") else ""

    monkeypatch.setattr(local, "_run", fake)
    pages = local.read_local("code", QUESTION, max_sources=2, roots={"code": tmp_path})
    assert calls and calls[0][1] == "explore"
    assert [p.url for p in pages] == [f"file://{src}"]
    assert pages[0].text.startswith("@dataclass(frozen=True)\nclass Caps:\n    per_day_usd")
    assert "\n\n        gives it back" in pages[0].text  # the jump in line numbers splits runs
    assert "189\t" not in pages[0].text


def test_code_without_any_tool_is_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(local.shutil, "which", lambda n: None)
    with pytest.raises(local.LocalError):
        local.read_local("code", QUESTION, max_sources=2, roots={"code": tmp_path})


def test_docs_match_first_and_cap(tmp_path):
    page = _write(tmp_path / "memoryfield" / "pages" / "a.md", "zebrafish ledger escalate\n")
    _write(tmp_path / "surface" / "docs" / "b.md", "zebrafish only\n")
    _write(tmp_path / "README.md", "ledger only\n")
    _write(tmp_path / "surface" / "var" / "c.md", "zebrafish ledger escalate\n")
    roots = {"docs": tmp_path}
    pages = local.read_local("docs", QUESTION, max_sources=5, roots=roots)
    assert pages[0].url == f"file://{page}"
    assert len(pages) == 3
    assert len(local.read_local("docs", QUESTION, max_sources=1, roots=roots)) == 1


def test_docs_reads_the_root_docs_folder(tmp_path):
    page = _write(tmp_path / "docs" / "research.md", "zebrafish ledger escalate\n")
    pages = local.read_local("docs", QUESTION, max_sources=1, roots={"docs": tmp_path})
    assert [p.url for p in pages] == [f"file://{page}"]


def test_a_focused_page_beats_a_long_one_that_sorts_first(tmp_path):
    # Live 2026-10-24: every file holding all keywords tied, and the name broke
    # the tie, so BATCH.md and DECISIONS.md led a question about research runs.
    _write(tmp_path / "AAA.md", "zebrafish ledger escalate\n" + "unrelated filler words\n" * 3000)
    focused = _write(tmp_path / "docs" / "zzz.md", "zebrafish ledger escalate\n" * 3 + "short\n")
    pages = local.read_local("docs", QUESTION, max_sources=2, roots={"docs": tmp_path})
    assert pages[0].url == f"file://{focused}"


def test_a_rare_keyword_outweighs_a_common_one(tmp_path):
    for n in range(6):
        _write(tmp_path / "docs" / f"common{n}.md", "ledger ledger\n")
    rare = _write(tmp_path / "docs" / "rare.md", "zebrafish\n")
    pages = local.read_local("docs", QUESTION, max_sources=1, roots={"docs": tmp_path})
    assert pages[0].url == f"file://{rare}"


def test_two_words_together_find_the_identifier_they_name(tmp_path):
    # Live 2026-10-24: "how does the gateway start a research run" ranked
    # install.sh first; the answer was `research_run`, the two words joined.
    for n in range(4):
        _write(tmp_path / "surface" / f"other{n}.py", "gateway research start\n" * 3)
    answer = _write(tmp_path / "surface" / "gw.py", "def research_run(gateway):\n    start()\n")
    question = "how does the gateway start a research run"
    pages = local.read_local("code", question, max_sources=1, roots={"code": tmp_path})
    assert pages[0].url == f"file://{answer}"


def test_code_searches_sidecars_the_root_ignores(tmp_path, monkeypatch):
    # pronis's .gitignore lists every nested repo, and rg obeys it from the root.
    monkeypatch.setattr(local.shutil, "which", lambda name: "rg" if name == "rg" else None)
    (tmp_path / ".git").mkdir()
    _write(tmp_path / ".gitignore", "/surface/\n")
    (tmp_path / "surface" / ".git").mkdir(parents=True)
    page = _write(tmp_path / "surface" / "a.py", "zebrafish ledger escalate\n")
    pages = local.read_local("code", QUESTION, max_sources=3, roots={"code": tmp_path})
    assert [p.url for p in pages] == [f"file://{page}"]


def test_request_words_are_not_keywords():
    question = "How does the gateway start a research run? Please examine the code and " \
        "documentation to explain the process."
    assert local.keywords(question) == ["gateway", "start", "research"]


def test_vault_request_words_are_not_keywords():
    # Live 2026-10-24: "owner" and "write" outranked the topic, and a one-source
    # vault run read a note that named Syncthing once instead of its setup note.
    question = "What did the owner write about Syncthing in my private notes?"
    assert local.keywords(question) == ["syncthing"]


def test_excerpt_is_verbatim_and_centred(tmp_path):
    body = "filler line\n" * 2000 + "the zebrafish ledger sits here\n" + "filler line\n" * 2000
    _write(tmp_path / "memoryfield" / "pages" / "big.md", body)
    (page,) = local.read_local("docs", QUESTION, max_sources=1, roots={"docs": tmp_path})
    assert len(page.text) <= local.EXCERPT_CHARS
    assert page.text in body
    assert "zebrafish ledger" in page.text


def test_vault_never_returns_data_mining_or_outside_links(tmp_path):
    vault, outside = tmp_path / "vault", tmp_path / "outside"
    ok = _write(vault / "Notes" / "ok.md", "zebrafish ledger escalate\n")
    _write(vault / "Data Mining" / "x.md", "zebrafish ledger escalate\n")
    _write(vault / "data mining" / "y.md", "zebrafish ledger escalate\n")
    _write(vault / ".obsidian" / "z.md", "zebrafish ledger escalate\n")
    _write(outside / "secret.md", "zebrafish ledger escalate\n")
    (vault / "link.md").symlink_to(outside / "secret.md")
    (vault / "linkdir").symlink_to(outside)
    # Population: rg alone finds the planted Data Mining files; the guard is what drops them.
    found = local._rg_files([vault], ["zebrafish"], ["*.md"])
    assert {p.name for p in found} >= {"ok.md", "x.md", "y.md"}
    pages = local.read_local("vault", QUESTION, max_sources=10, roots={"vault": vault})
    assert [p.url for p in pages] == [f"file://{ok}"]


def test_readable_refuses_a_symlink_out_of_the_root(tmp_path):
    root, outside = tmp_path / "root", tmp_path / "out"
    _write(outside / "s.md", "x")
    root.mkdir()
    (root / "l.md").symlink_to(outside / "s.md")
    assert local._readable(root / "l.md", root, frozenset()) is None


@pytest.mark.parametrize("folder", [".pronis-shared", ".hai-shared"])
def test_the_shared_folder_is_never_read_under_either_name(tmp_path, folder):
    _write(tmp_path / folder / "stores" / "a.md", "x")
    _write(tmp_path / "docs" / "a.md", "x")
    assert local._readable(tmp_path / folder / "stores" / "a.md", tmp_path, frozenset()) is None
    assert local._readable(tmp_path / "docs" / "a.md", tmp_path, frozenset()) is not None


def test_big_files_are_skipped(tmp_path):
    _write(tmp_path / "memoryfield" / "pages" / "big.md", "zebrafish " * 200_000)
    assert local.read_local("docs", QUESTION, max_sources=3, roots={"docs": tmp_path}) == []


def test_code_ranks_source_before_tests(tmp_path):
    test = _write(tmp_path / "surface" / "tests" / "test_a.py", "zebrafish ledger escalate\n" * 5)
    source = _write(tmp_path / "surface" / "src" / "a.py", "zebrafish ledger\n" + "x = 1\n" * 50)
    pages = local.read_local("code", QUESTION, max_sources=2, roots={"code": tmp_path})
    assert [p.url for p in pages] == [f"file://{source}", f"file://{test}"]
