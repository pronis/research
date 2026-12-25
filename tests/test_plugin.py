"""The engine-facing tool: registered, verdict first, and never blocking the turn."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from openjarvis.core.registry import ToolRegistry

from research import plugin
from research.plugin import (
    PrivateResearchTool,
    ResearchTool,
    ResearchToolError,
    capability,
    frame_reply,
    start_run,
    wiki_coverage,
)
from research.verdict import Verdict
from tests.test_skills import seeded  # noqa: F401


class Spy:
    """The transport seam: a run is "started" by recording the question."""

    def __init__(self, error: str = "") -> None:
        self.questions: list[str] = []
        self.sources: list[int] = []
        self.where: list[tuple[str, ...]] = []
        self.selection: list[str | None] = []
        self.depth: list[str | None] = []
        self.error = error

    def __call__(
        self, question: str, sources: int, where: tuple[str, ...], selection: str | None = None,
        depth: str | None = None,
    ) -> str:
        if self.error:
            raise ResearchToolError(self.error)
        self.questions.append(question)
        self.sources.append(sources)
        self.where.append(where)
        self.selection.append(selection)
        self.depth.append(depth)
        return question


@pytest.fixture
def tool(seeded: Path, tmp_path: Path):  # noqa: F811
    def build(start: Spy) -> ResearchTool:
        return ResearchTool(
            start=start,
            skills_root=seeded,
            wiki_root=tmp_path / "wiki",
            audit=tmp_path / "verdicts.jsonl",
        )

    return build


def test_the_tool_is_registered_under_research():
    assert ToolRegistry.contains("research")
    spec = ToolRegistry.create("research").spec
    assert spec.name == "research"
    assert spec.parameters["required"] == ["question"]
    assert spec.parameters["properties"]["sources"]["maximum"] == plugin.MAX_SOURCES


def test_a_covered_question_answers_can_without_a_run(tool, tmp_path: Path):
    spy = Spy()
    result = tool(spy).execute(question="write a readme for this repository")
    assert result.success
    assert "crafting-readmes" in result.content
    # The model still has a skill to follow, so the turn goes on.
    assert not result.metadata.get("ends_turn")
    assert spy.questions == []
    row = json.loads((tmp_path / "verdicts.jsonl").read_text().splitlines()[-1])
    assert row["verdict"] == Verdict.CAN.value
    assert any(o.startswith("wiki_rows=") for o in row["observables"])


def test_an_uncovered_question_starts_one_background_run(tool, tmp_path: Path, monkeypatch):
    monkeypatch.delenv(plugin.SELECTION_ENV, raising=False)
    spy = Spy()
    result = tool(spy).execute(question="what changed in the caddy reverse proxy config")
    assert result.success
    assert spy.questions == ["what changed in the caddy reverse proxy config"]
    assert spy.sources == [plugin.DEFAULT_SOURCES]
    # No place named and evidence by default: the run chooses the places itself.
    assert spy.where == [None] and spy.selection == ["evidence"]
    assert "minutes" in result.content
    assert result.metadata["ends_turn"] is True
    row = json.loads((tmp_path / "verdicts.jsonl").read_text().splitlines()[-1])
    assert row["verdict"] == Verdict.ESCALATE.value


def test_a_refused_run_is_reported_not_swallowed(tool):
    result = tool(Spy(error="a research run is already going")).execute(
        question="what is a caddy reverse proxy"
    )
    assert not result.success
    assert "already going" in result.content


def test_the_agent_chooses_how_many_sources_a_run_reads(tool):
    spy = Spy()
    question = "what changed in the caddy reverse proxy config"
    assert tool(spy).execute(question=question, sources="8").success
    for bad in (0, 13, "many", True):
        assert not tool(spy).execute(question=question, sources=bad).success
    assert spy.sources == [8]


def test_the_agent_chooses_where_to_look_among_the_open_places(tool):
    spy = Spy()
    question = "how does the gateway start a research run"
    assert tool(spy).execute(question=question, where=["code", "docs", "code"]).success
    assert tool(spy).execute(question=question, where="docs").success
    for bad in ([], ["vault"], ["web", "vault"], ["moon"], 3):
        assert not tool(spy).execute(question=question, where=bad).success
    assert spy.where == [("code", "docs"), ("docs",)]


def test_a_local_only_run_skips_the_web_verdict(tool, tmp_path: Path):
    spy = Spy()
    # Covered by an installed skill, which would answer `can` for a web run.
    assert tool(spy).execute(question="write a readme for this repository", where=["code"]).success
    assert spy.where == [("code",)]
    assert not (tmp_path / "verdicts.jsonl").exists()


def test_research_private_is_registered_asks_first_and_searches_only_the_vault(tmp_path: Path):
    assert ToolRegistry.contains("research_private")
    spec = ToolRegistry.create("research_private").spec
    # Without the flag the engine's ToolExecutor never reaches the approval gate.
    assert spec.requires_confirmation is True
    assert "where" not in spec.parameters["properties"]
    assert ToolRegistry.create("research").spec.requires_confirmation is False

    spy = Spy()
    private = PrivateResearchTool(
        start=spy, skills_root=tmp_path / "absent", wiki_root=tmp_path / "wiki",
        audit=tmp_path / "verdicts.jsonl",
    )
    assert private.execute(question="what did I note about sleep", where=["web"]).success
    assert spy.where == [(plugin.VAULT,)]
    assert not private.execute(question=" ").success


def test_an_empty_question_never_reaches_the_surface(tool):
    spy = Spy()
    assert not tool(spy).execute(question="   ").success
    assert not tool(spy).execute(question="q" * 501).success
    assert spy.questions == []


def test_a_bare_link_is_sent_back_for_the_persons_question(tool):
    # 2026-12-24: "how do I go for signing this? <gist>" reached the run as the link alone, so the
    # page answered what the gist is, never how to sign it.
    spy = Spy()
    refused = tool(spy).execute(question=" https://gist.github.com/someone/4cc96f01be5b ")
    assert not refused.success and "whole question" in refused.content
    assert tool(spy).execute(question="how do I sign this? https://gist.github.com/someone/4cc9").success
    assert spy.questions == ["how do I sign this? https://gist.github.com/someone/4cc9"]


def test_no_installed_library_leaves_the_verdict_unknown(tmp_path: Path):
    assert capability("anything", skills_root=tmp_path / "absent") is None


def test_coverage_counts_wiki_pages_sharing_a_word(tmp_path: Path):
    root = tmp_path / "wiki"
    root.mkdir()
    (root / "caddy-reverse-proxy.md").write_text("x", encoding="utf-8")
    (root / "kokoro-voices.md").write_text("x", encoding="utf-8")
    coverage = wiki_coverage(root)
    assert coverage("how do I configure caddy") == 1
    assert coverage("nothing in here") == 0


def test_only_the_two_answer_frames_are_read_as_an_answer():
    assert frame_reply('{"type": "SNAPSHOT"}') is None
    assert frame_reply("not json") is None
    assert frame_reply('{"name": "research.started", "value": {"question": "q"}}') == (True, "q")
    assert frame_reply('{"name": "research.error", "value": {"error": "busy"}}') == (False, "busy")


def test_start_run_speaks_the_gateway_protocol(tmp_path: Path, monkeypatch):
    """Against a loopback stand-in for surface: bearer token in, one frame out."""
    serve = pytest.importorskip("websockets.sync.server").serve
    principals: list[str] = []

    def read_token(principal: str = plugin.PRINCIPAL) -> str:
        principals.append(principal)
        return f"s3cret-{principal}"

    monkeypatch.setattr("research.plugin.read_token", read_token)
    seen: dict = {}

    def handler(connection):
        seen["auth"] = connection.request.headers.get("authorization")
        # The opening snapshot a real gateway sends before anything is asked.
        connection.send(json.dumps({"type": "SNAPSHOT"}))
        seen["sent"] = json.loads(connection.recv())
        started = {"name": "research.started", "value": {"question": seen["sent"]["question"]}}
        connection.send(json.dumps(started))

    with serve(handler, "127.0.0.1", 0) as server:
        port = server.socket.getsockname()[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            assert start_run("why", 7, url=f"ws://127.0.0.1:{port}", timeout=5) == "why"
            sent = seen["sent"]
            assert seen["auth"] == "Bearer s3cret-research"
            assert start_run("why", 2, ("vault",), url=f"ws://127.0.0.1:{port}", timeout=5)
        finally:
            server.shutdown()
            thread.join(timeout=2)

    assert sent == {
        "type": "research.run", "question": "why", "sources": 7, "where": ["web", "code", "docs"]
    }
    # A vault run goes in as the engine, the only non-cockpit principal the gateway lets in.
    assert seen["sent"]["where"] == ["vault"]
    assert seen["auth"] == "Bearer s3cret-gateway"
    assert principals == ["research", "gateway"]


def test_a_dead_surface_is_one_message(monkeypatch):
    monkeypatch.setattr("research.plugin.read_token", lambda principal="research": "s3cret")
    with pytest.raises(ResearchToolError, match="did not take the run"):
        start_run("why", url="ws://127.0.0.1:1", timeout=2)


# --- the engine's venv is not this lane's venv ------------------------------


def test_the_plugin_never_drags_the_web_stack_into_the_engine() -> None:
    """Importing the plugin must not reach `.cli` or `.synth`.

    The engine imports this module into its own venv, which has openjarvis and
    none of this lane's dependencies — the first thing down that chain is
    `.fetch`, which needs trafilatura. `load_plugins` treats an ImportError as a
    warning and carries on, so the failure would be a `research` tool that
    silently never exists.
    """
    probe = (
        "import sys, research.plugin;"
        "print(sorted(m for m in sys.modules if m.startswith('research.')))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, timeout=60
    )
    assert proc.returncode == 0, proc.stderr
    loaded = proc.stdout.strip()
    assert "research.synth" not in loaded, loaded
    assert "research.cli" not in loaded, loaded


def test_the_engine_side_constants_match_the_lane_they_mirror() -> None:
    # Restated rather than imported, so this is the only thing stopping them
    # drifting apart. This test runs in the venv that can import both.
    from research import cli, synth

    assert plugin.MAX_QUESTION_CHARS == cli.MAX_QUESTION_CHARS
    assert plugin.DEFAULT_SOURCES == synth.DEFAULT_MAX_SOURCES
    assert plugin.SELECTIONS == tuple(synth.SELECTIONS)
    assert plugin.DEPTHS == synth.DEPTHS
    assert plugin.MAX_SOURCES == synth.MAX_SOURCES
    assert (*plugin.OPEN_PLACES, plugin.VAULT) == synth.PLACES
    assert plugin.DEFAULT_WIKI == cli.DEFAULT_WIKI
    assert plugin.token_path() == synth.token_path()


def test_selection_is_optional_validated_and_always_resolved(tool, monkeypatch):
    # Resolved here, not in the run: whether the tool names places depends on it.
    monkeypatch.delenv(plugin.SELECTION_ENV, raising=False)
    spec = ToolRegistry.create("research").spec
    assert spec.parameters["properties"]["selection"]["enum"] == list(plugin.SELECTIONS)
    assert "selection" not in PrivateResearchTool().spec.parameters["properties"]
    spy = Spy()
    assert tool(spy).execute(question="what changed in the caddy proxy config").success
    assert spy.selection == [plugin.DEFAULT_SELECTION]
    spy = Spy()
    assert tool(spy).execute(
        question="what changed in the caddy proxy config", selection="fixed", where=["code"]
    ).success
    assert spy.selection == ["fixed"]
    spy = Spy()
    result = tool(spy).execute(question="what changed in the caddy proxy", selection="luck")
    assert not result.success and "selection must be one of" in result.content
    assert spy.questions == []


def test_start_run_sends_selection_only_when_given(monkeypatch):
    sent = []

    class Socket:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def send(self, data):
            sent.append(json.loads(data))

        def recv(self, timeout=None):
            return json.dumps({"name": "research.started", "value": {"question": "q"}})

    import websockets.sync.client as client

    monkeypatch.setattr(client, "connect", lambda *a, **k: Socket())
    monkeypatch.setattr(plugin, "read_token", lambda principal: "t")
    start_run("q", 3, ("code",))
    start_run("q", 3, ("code",), "fixed")
    assert "selection" not in sent[0] and sent[1]["selection"] == "fixed"


def test_fixed_with_no_where_reads_every_open_place(tool, monkeypatch):
    monkeypatch.setenv(plugin.SELECTION_ENV, "fixed")
    spy = Spy()
    assert tool(spy).execute(question="what changed in the caddy reverse proxy config").success
    assert spy.where == [plugin.OPEN_PLACES] and spy.selection == ["fixed"]


def test_a_named_where_is_passed_as_given(tool, monkeypatch):
    monkeypatch.delenv(plugin.SELECTION_ENV, raising=False)
    spy = Spy()
    assert tool(spy).execute(question="where is the cockpit layout", where=["code"]).success
    assert spy.where == [("code",)] and spy.selection == ["evidence"]


def test_selection_setting_names_match_synth():
    from research import synth

    assert plugin.SELECTION_ENV == synth.SELECTION_ENV
    assert plugin.DEFAULT_SELECTION == synth.DEFAULT_SELECTION


def test_depth_is_optional_validated_and_sent_only_when_given(tool):
    question = "what changed in the caddy reverse proxy config"
    spec = ToolRegistry.create("research").spec
    assert spec.parameters["properties"]["depth"]["enum"] == list(plugin.DEPTHS)
    assert "depth" not in spec.parameters["required"]
    assert "depth" not in PrivateResearchTool().spec.parameters["properties"]
    spy = Spy()
    assert tool(spy).execute(question=question).success
    assert tool(spy).execute(question=question, depth="extended").success
    assert tool(spy).execute(question=question, depth="normal", where=["code"]).success
    assert spy.depth == [None, "extended", "normal"]
    for bad in ("deep", "", 2):
        result = tool(spy).execute(question=question, depth=bad)
        assert not result.success and "depth must be one of" in result.content
    assert len(spy.questions) == 3


def test_a_transport_written_before_depth_still_fits(tool):
    calls = []

    def old(question, sources, where, selection=None):
        calls.append((question, selection))
        return question

    assert tool(old).execute(question="what changed in the caddy proxy config").success
    assert len(calls) == 1


def test_start_run_sends_depth_only_when_given(monkeypatch):
    sent = []

    class Socket:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def send(self, data):
            sent.append(json.loads(data))

        def recv(self, timeout=None):
            return json.dumps({"name": "research.started", "value": {"question": "q"}})

    import websockets.sync.client as client

    monkeypatch.setattr(client, "connect", lambda *a, **k: Socket())
    monkeypatch.setattr(plugin, "read_token", lambda principal: "t")
    start_run("q", 3, ("web",))
    start_run("q", 3, ("web",), None, "extended")
    assert "depth" not in sent[0] and sent[1]["depth"] == "extended"


# ---- a run for someone else waits for its findings (pronis D.161) ---------------------------


@pytest.fixture
def someone_else():
    from openjarvis.security import talk_scope

    token = talk_scope.ASKER.set("Ada (matrix)")
    yield
    talk_scope.ASKER.reset(token)


FINDINGS = {
    "digest": "Both franchises started in the 1960s and 1970s.",
    "sources": ["a", "b"],
    "claims": [{"text": "Star Trek aired in 1966.", "url": "https://a.example", "quote": "1966"}],
}


def _lent_tool(lent, tmp_path, start=None):
    return ResearchTool(start=start or Spy(), lent=lent, wiki_root=tmp_path / "wiki",
                        audit=tmp_path / "v.jsonl")


def test_someone_elses_research_is_web_only_unsaved_and_returns_findings(someone_else, tmp_path):
    seen = []

    def lent(argv, timeout):
        seen.append((argv, timeout))
        return "progress noise\n" + json.dumps(FINDINGS)

    started = Spy()
    tool = _lent_tool(lent, tmp_path, started)
    result = tool.execute(question="star trek or star wars, which came first?", depth="extended")

    assert "1. Star Trek aired in 1966. [1]" in result.content
    assert "[1] https://a.example" in result.content
    assert result.success is True
    assert "ends_turn" not in (result.metadata or {})
    assert started.questions == []  # no background run, no wiki page
    argv, timeout = seen[0]
    assert argv[argv.index("ask"):argv.index("--")] == [
        "ask", "--no-save", "--no-critic", "--where", "web",
        "--depth", "extended", "--max-sources", "3"]
    assert argv[-1] == "star trek or star wars, which came first?" and timeout == 1800.0
    assert tool.is_local is False  # findings are web pages: stamped EXTERNAL
    assert list(tool.spec.parameters["properties"]) == ["question", "depth"]
    assert tool.spec.timeout_seconds > 1800


def test_someone_elses_failed_research_never_shows_the_cli_error(someone_else, tmp_path):
    error = json.dumps({"error": "/home/x: 503 at 127.0.0.1"})
    result = _lent_tool(lambda a, t: error, tmp_path).execute(question="q")
    assert result.success is False
    assert "/home" not in result.content and "127.0.0.1" not in result.content


def test_someone_elses_second_research_is_refused_while_one_runs(someone_else, tmp_path):
    plugin._lent_lock.acquire()
    try:
        result = _lent_tool(lambda a, t: json.dumps(FINDINGS), tmp_path).execute(question="q")
    finally:
        plugin._lent_lock.release()
    assert result.success is False and result.content == plugin.LENT_BUSY


def test_a_lent_run_stays_on_the_owners_local_models(monkeypatch):
    monkeypatch.setenv("PRONIS_RESEARCH_ESCALATE", "reason")
    monkeypatch.setenv("PRONIS_RESEARCH_MODEL", "cloud:x")
    captured = {}

    def fake_run(argv, **kw):
        captured.update(kw["env"])
        return subprocess.CompletedProcess(argv, 0, stdout="{}", stderr="")

    monkeypatch.setattr(plugin.subprocess, "run", fake_run)
    plugin.run_lent(["x"], 1.0)
    assert "PRONIS_RESEARCH_ESCALATE" not in captured
    assert captured["PRONIS_RESEARCH_MODEL"] == "any-local"


def test_the_owners_research_and_research_private_never_lend(someone_else, tmp_path):
    assert PrivateResearchTool().spec.name == "research_private"
    assert PrivateResearchTool().is_local is True


def test_both_specs_tell_the_model_to_search_by_role_not_name(tool, someone_else):
    # The owner, 2026-12-09: research names no private person; roles and such instead.
    from openjarvis.security import talk_scope

    from research.plugin import QUERY_PRIVACY

    if not QUERY_PRIVACY:
        pytest.skip("this venv's engine predates QUERY_PRIVACY (engine 2026-12-09)")
    lent = tool(Spy()).spec.description
    token = talk_scope.ASKER.set("")
    own = tool(Spy()).spec.description
    talk_scope.ASKER.reset(token)
    assert QUERY_PRIVACY in lent and QUERY_PRIVACY in own
