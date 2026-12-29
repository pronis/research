"""``pronis-research`` the CLI: the JSON shapes surface's gateway parses off
stdout, and the ``{"error": ...}``/exit-1 contract on any failure.

Nothing here reaches the live web or a real model — same fake HTTP server and
scripted-model seam `test_pipeline.py` drives `synth.research` with, passed
straight through `cmd_ask`'s own `chat`/`search_kwargs` parameters.
"""

from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest

from research.cli import _labels, cmd_ask, cmd_list, cmd_show, main
from research.panel import panel, validate
from research.polite import RateLimiter
from research.rating import annotate_markdown, load
from research.review import ReviewDir
from research.wiki import Page, Wiki

from .conftest import strip_ratings

QUESTION = "why did ruff win"

PAGE = b"""<html><body><article><h1>Ruff</h1>
<p>Ruff is a Python linter and formatter written in Rust.</p>
</article></body></html>"""

REPLY = json.dumps(
    {
        "digest": "Ruff took over.",
        "links": ["Python Tooling"],
        "claims": [
            {
                "text": "Ruff is a Python linter and formatter written in Rust.",
                "source": 1,
                "quote": "written in Rust",
                "key": "what-it-is",
                "confidence": 0.9,
            }
        ],
    }
)


class WebHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, *args):
        pass


def _scripted_search(base_url: str):
    def search_fn(query, **kwargs):
        return [{"title": "Ruff", "href": f"{base_url}/ruff", "body": "one binary"}]

    return search_fn


def _ask(wiki: Wiki, base_url: str, question: str = QUESTION, **kw):
    return cmd_ask(
        wiki,
        question,
        chat=lambda messages: REPLY,
        search_kwargs={"search_fn": _scripted_search(base_url), "limiter": RateLimiter(0)},
        **kw,
    )


def _critic_ask(wiki: Wiki, base_url: str, critic_chat):
    return cmd_ask(
        wiki,
        QUESTION,
        chat=lambda messages: REPLY,
        critic=True,
        critic_chat=critic_chat,
        search_kwargs={"search_fn": _scripted_search(base_url), "limiter": RateLimiter(0)},
    )


# --- list -----------------------------------------------------------------


def test_list_on_an_empty_wiki_returns_no_pages(tmp_path):
    assert cmd_list(Wiki(tmp_path / "wiki")) == {"pages": []}


def test_list_sorts_newest_updated_first(tmp_path):
    wiki = Wiki(tmp_path / "wiki")
    wiki.save(Page(slug="old", title="Old", links=["x"], updated="2020-01-01"))
    wiki.save(Page(slug="new", title="New", links=["x"], updated="2026-01-01"))

    assert [p["slug"] for p in cmd_list(wiki)["pages"]] == ["new", "old"]


# --- ask --------------------------------------------------------------------


def test_ask_writes_a_page_whose_panel_validates(make_server, tmp_path):
    wiki = Wiki(tmp_path / "wiki")
    with make_server(WebHandler) as base_url:
        result = _ask(wiki, base_url)

    assert result["slug"] == "why-did-ruff-win"
    assert result["title"] == QUESTION
    assert validate(result["panel"]) == []
    assert [s["url"] for s in result["sources"]] == [f"{base_url}/ruff"]
    assert result["unverified"] == []
    # The page file stays as written; the returned text adds each claim's rating to its line.
    on_disk = wiki.path(result["slug"]).read_text()
    assert result["markdown"] != on_disk
    assert result["markdown"] == annotate_markdown(on_disk, load(wiki.root, result["slug"]))


def test_ask_names_each_source_with_the_critics_authority_and_reason(make_server, tmp_path):
    reply = json.dumps({"ranked": [{"n": 1, "why": "the project's own docs"}]})
    with make_server(WebHandler) as base_url:
        result = _critic_ask(Wiki(tmp_path / "wiki"), base_url, lambda messages: reply)

    (source,) = result["sources"]
    assert {k: source[k] for k in ("url", "authority", "why")} == {
        "url": f"{base_url}/ruff", "authority": 3, "why": "the project's own docs"
    }
    assert source["rating"]["url"] == f"{base_url}/ruff"
    assert result["critic_error"] is None


def test_ask_reports_a_failed_critic_and_still_answers(make_server, tmp_path):
    with make_server(WebHandler) as base_url:
        result = _critic_ask(Wiki(tmp_path / "wiki"), base_url, lambda messages: "nope")

    assert [s["url"] for s in result["sources"]] == [f"{base_url}/ruff"]
    assert result["critic_error"]


def test_the_critic_is_on_by_default_and_no_critic_turns_it_off():
    from research.cli import _build_parser

    assert _build_parser().parse_args(["ask", "q"]).critic is True
    assert _build_parser().parse_args(["ask", "--no-critic", "q"]).critic is False


def test_where_is_a_comma_list_of_known_places_and_the_web_by_default(capsys):
    from research.cli import _build_parser

    parse = _build_parser().parse_args
    # None, not ["web"]: an omitted --where is how a run knows the caller did not choose.
    assert parse(["ask", "q"]).where is None
    assert parse(["ask", "--where", "code, docs,code", "q"]).where == ["code", "docs"]
    for bad in ("", "moon", "web,moon"):
        with pytest.raises(SystemExit):
            parse(["ask", "--where", bad, "q"])


def test_ask_commits_the_page_through_review_dir(make_server, tmp_path):
    wiki = Wiki(tmp_path / "review" / "wiki")
    with make_server(WebHandler) as base_url:
        result = _ask(wiki, base_url)

    changes = ReviewDir(wiki.root.parent).since("1970-01-01")
    assert "wiki" in changes
    assert set(changes["wiki"][0].paths) == {
        f"wiki/{result['slug']}.md",
        f"wiki/.ratings/{result['slug']}.json",
    }, "the page and its ratings are one commit, so one undo covers both"


def test_ask_commits_the_page_itself_never_a_second_copy_of_it(make_server, tmp_path):
    """The committed path and `Wiki.path` are one file.

    `ReviewDir.write` lands its content at `<root>/<kind>/<relpath>`. Rooted at
    the wiki's own directory that is `<wiki>/wiki/<slug>.md` — a copy, with the
    real page left out of every commit. Rooting it one level up makes the two
    paths the same file, which is what this asserts: exactly one `.md` carrying
    this slug exists under the review root, and git is tracking it.
    """
    wiki = Wiki(tmp_path / "review" / "wiki")
    with make_server(WebHandler) as base_url:
        result = _ask(wiki, base_url)

    copies = sorted(p.relative_to(tmp_path) for p in (tmp_path / "review").rglob("*.md"))
    assert copies == [Path("review/wiki") / f"{result['slug']}.md"]
    on_disk = (tmp_path / "review" / copies[0].relative_to("review")).read_text()
    assert on_disk == strip_ratings(result["markdown"])

    tracked = ReviewDir(wiki.root.parent).since("1970-01-01")["wiki"][0].paths
    assert f"wiki/{result['slug']}.md" in tracked


def test_ask_caps_the_question_at_500_characters_as_an_error_not_a_truncation(tmp_path):
    with pytest.raises(ValueError):
        cmd_ask(Wiki(tmp_path / "wiki"), "x" * 501)


def test_ask_refuses_an_empty_question(tmp_path):
    with pytest.raises(ValueError):
        cmd_ask(Wiki(tmp_path / "wiki"), "   ")


# --- show --------------------------------------------------------------------


def test_show_round_trips_what_ask_wrote(make_server, tmp_path):
    wiki = Wiki(tmp_path / "wiki")
    with make_server(WebHandler) as base_url:
        written = _ask(wiki, base_url)

    shown = cmd_show(wiki, written["slug"])

    assert shown == {
        "slug": written["slug"],
        "title": written["title"],
        "updated": written["updated"],
        "panel": panel(
            wiki.load(written["slug"]), ratings=_labels(load(wiki.root, written["slug"]))
        ),
        "markdown": written["markdown"],
    }


def test_show_an_unknown_slug_is_an_error_not_a_crash(tmp_path):
    with pytest.raises(ValueError):
        cmd_show(Wiki(tmp_path / "wiki"), "does-not-exist")


# --- main(): argv wiring and the {"error": ...}/exit-1 contract -------------


def test_main_prints_one_json_object_and_exits_0(tmp_path, capsys):
    rc = main(["list", "--wiki", str(tmp_path / "wiki")])

    assert rc == 0
    out = capsys.readouterr().out
    assert out.count("\n") == 1  # exactly one line, exactly one object
    assert json.loads(out) == {"pages": []}


def test_main_reports_a_failure_as_error_json_and_exits_1(tmp_path, capsys):
    rc = main(["show", "nope", "--wiki", str(tmp_path / "wiki")])

    assert rc == 1
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"error": "no such page: 'nope'"}
    assert "no such page" in captured.err


def test_main_rejects_an_over_long_question_before_touching_the_wiki(tmp_path, capsys):
    rc = main(["ask", "x" * 501, "--wiki", str(tmp_path / "wiki")])

    assert rc == 1
    assert "error" in json.loads(capsys.readouterr().out)


def test_main_takes_the_argv_the_gateway_builds_and_refuses_too_many_sources(tmp_path, capsys):
    # surface sends `ask --max-sources N -- <question>`, so a question
    # starting with a dash is still the question, never an option.
    rc = main(["ask", "--max-sources", "13", "--wiki", str(tmp_path / "wiki"), "--", "-x why"])

    assert rc == 1
    assert json.loads(capsys.readouterr().out) == {"error": "max_sources must be 1-12, got 13"}


def test_wiki_defaults_from_this_files_own_path_not_the_working_directory():
    from research.cli import DEFAULT_WIKI, REPO_ROOT

    assert DEFAULT_WIKI == REPO_ROOT / "var" / "review" / "wiki"
    # REPO_ROOT is this repo and not whatever directory the gateway spawned us
    # from: the gateway runs out of surface, so a cwd-relative default would
    # write the wiki into a sibling lane's checkout.
    assert (REPO_ROOT / "pyproject.toml").is_file()
    # The wiki sits *inside* a review root, which is what lets `ReviewDir`
    # commit the page itself rather than a copy of it (see cmd_ask).
    assert DEFAULT_WIKI.parent.name == "review"


def test_ask_records_the_run_for_the_ledger_even_when_it_fails(tmp_path, monkeypatch):
    """A `running` line, then `failed` under the same id, naming the job that started it."""
    import research.cli as cli

    monkeypatch.setenv("PRONIS_RUN_PARENT", "prospect-1")
    with pytest.raises(ValueError):
        cmd_ask(Wiki(tmp_path / "wiki"), "   ")
    rows = [json.loads(line) for line in cli.RUNS.read_text().splitlines()]
    assert [r["status"] for r in rows] == ["running", "failed"]
    assert rows[0]["id"] == rows[1]["id"]
    # A run killed by a signal never writes its closing line; the pid is what
    # lets the ledger tell that run from one still going.
    assert rows[0]["pid"] == os.getpid()
    cmdline = Path(f"/proc/{os.getpid()}/cmdline").read_bytes().decode().rstrip("\0")
    assert rows[0]["argv"] == cmdline.split("\0")
    assert rows[1]["parent"] == "prospect-1" and rows[1]["seconds"] >= 0


def test_the_cli_starts_without_the_slow_libraries() -> None:
    """The cockpit runs `list` on every load and its socket waits for it.

    trafilatura and openjarvis's skills took 2.5 of the 2.9 seconds `list` cost,
    and only `ask`, `skill-draft` and the lint use them: they load there.
    """
    import subprocess
    import sys

    probe = (
        "import sys, research.cli;"
        "print(sorted(m for m in sys.modules if m.split('.')[0] in ('trafilatura', 'openjarvis')))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, timeout=60
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "[]"


def test_selection_flag_takes_a_registered_name_and_defaults_to_the_setting(capsys):
    from research.cli import _build_parser

    parse = _build_parser().parse_args
    assert parse(["ask", "q"]).selection is None
    assert parse(["ask", "--selection", "fixed", "q"]).selection == "fixed"
    with pytest.raises(SystemExit):
        parse(["ask", "--selection", "luck", "q"])


def test_the_run_record_and_result_say_which_selection_ran_and_what_it_skipped(
    tmp_path, monkeypatch
):
    import research.cli as cli
    from research import synth

    seen = {}

    def fake_research(question, **kw):
        seen.update(kw)
        page = synth.Page(slug="s", title="t", topics=[], links=[], digest="d")
        return synth.ResearchResult(
            question=question, page=page, where=["code"], selection="evidence",
            skipped={"web": "strong local"}, stopped={"code": 2},
        )

    monkeypatch.setattr(cli, "research", fake_research)
    review = type("Review", (), {"write": lambda *a, **k: None})
    monkeypatch.setattr(cli, "ReviewDir", lambda root: review())
    wiki = Wiki(tmp_path / "wiki")
    wiki.path("s").parent.mkdir(parents=True, exist_ok=True)
    wiki.path("s").write_text("x")
    result = cmd_ask(wiki, "q", selection="evidence")
    assert seen["selection"] == "evidence" and seen["where"] is None
    assert (result["selection"], result["skipped"], result["stopped"]) == (
        "evidence", {"web": "strong local"}, {"code": 2}
    )
    row = [json.loads(line) for line in cli.RUNS.read_text().splitlines()][-1]
    assert row["selection"] == "evidence" and row["skipped"] == {"web": "strong local"}
    assert row["stopped"] == {"code": 2} and row["where"] == ["code"]


def test_search_prints_the_hits_web_search_returns(monkeypatch, capsys):
    """The door's fallback when its SearXNG fails: the same chain `ask` searches with."""
    from research import cli
    from research.search import SearchResult

    seen = {}

    def fake(query, *, max_results):
        seen.update(query=query, max_results=max_results)
        return [SearchResult("Le Soir", "https://www.lesoir.be/", "Actualités")]

    monkeypatch.setattr(cli, "web_search", fake)
    rc = main(["search", "--max-results", "5", "--", "-actualités belges"])

    assert rc == 0
    assert seen == {"query": "-actualités belges", "max_results": 5}
    assert json.loads(capsys.readouterr().out) == {
        "results": [{"title": "Le Soir", "url": "https://www.lesoir.be/", "snippet": "Actualités"}]
    }


def test_search_refuses_a_result_count_out_of_range(capsys):
    assert main(["search", "--max-results", "0", "x"]) == 1
    assert "max-results" in json.loads(capsys.readouterr().out)["error"]


# --- asked_by ---------------------------------------------------------------


def test_an_owner_page_says_so_and_keeps_it_when_an_agent_re_asks(make_server, tmp_path):
    wiki = Wiki(tmp_path / "wiki")
    with make_server(WebHandler) as base_url:
        mine = _ask(wiki, base_url, asked_by="owner")
        assert "\nasked_by: owner\n" in mine["markdown"]
        assert mine["asked_by"] == "owner" and mine["modified"].startswith("20")
        assert strip_ratings(mine["markdown"]) == wiki.path(mine["slug"]).read_text()
        # An agent's run on the same question extends the page; the mark stays.
        _ask(wiki, base_url)

    assert wiki.load(mine["slug"]).asked_by == "owner"
    [listed] = cmd_list(wiki)["pages"]
    assert listed["asked_by"] == "owner"
    assert listed["modified"].startswith("20")


def test_a_page_an_agent_asked_for_carries_no_mark(make_server, tmp_path):
    wiki = Wiki(tmp_path / "wiki")
    with make_server(WebHandler) as base_url:
        result = _ask(wiki, base_url)

    assert "asked_by" not in result["markdown"]
    assert cmd_list(wiki)["pages"][0]["asked_by"] == ""


def test_asked_by_takes_only_owner():
    from research.cli import _build_parser

    parse = _build_parser().parse_args
    assert parse(["ask", "q"]).asked_by == ""
    assert parse(["ask", "--asked-by", "owner", "q"]).asked_by == "owner"
    with pytest.raises(SystemExit):
        parse(["ask", "--asked-by", "talk", "q"])


def test_each_run_is_its_own_task_for_the_cloud_caps(tmp_path, monkeypatch):
    """Every run sent `x-pronis-task: research`, so context's per-task cap summed every
    research call ever made and refused the model estimate's at $0.41 of $0.50 (2026-11-23)."""
    import research.cli as cli
    from research import synth

    tasks = []

    def fake_research(question, **kw):
        tasks.append(synth.RUN_TASK.get())
        page = synth.Page(slug="s", title="t", topics=[], links=[], digest="d")
        return synth.ResearchResult(question=question, page=page, where=["web"])

    monkeypatch.setattr(cli, "research", fake_research)
    cmd_ask(None, "q")
    cmd_ask(None, "q")
    ids = [json.loads(line)["id"] for line in cli.RUNS.read_text().splitlines()][::2][-2:]
    assert tasks == [f"research-{i}" for i in ids] and tasks[0] != tasks[1]
    assert synth.RUN_TASK.get() == "research"


# --- a damaged rating file never costs the answer or the page -----------------------


def test_a_corrupt_rating_file_makes_show_and_ask_warn_instead_of_crash(
    make_server, tmp_path, capsys
):
    wiki = Wiki(tmp_path / "review" / "wiki")
    with make_server(WebHandler) as base_url:
        first = _ask(wiki, base_url)
        sidecar = wiki.root / ".ratings" / f"{first['slug']}.json"
        assert sidecar.exists(), "the run stored its ratings"
        sidecar.write_text("{not json")

        shown = cmd_show(wiki, first["slug"])
        assert shown["warning"].startswith("ratings not shown")
        assert shown["markdown"] == wiki.path(first["slug"]).read_text(), "no rating laid over it"
        assert shown["panel"] and shown["title"]

        again = _ask(wiki, base_url)
    assert again["warning"].startswith("ratings not saved"), "the answer still came back"
    assert again["markdown"] and wiki.path(first["slug"]).exists()
    assert "ratings not" in capsys.readouterr().err, "and the reader is told on stderr"
