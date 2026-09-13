"""The engine-facing tool: registered, verdict first, and never blocking the turn."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest
from openjarvis.core.registry import ToolRegistry

from hai_research.plugin import (
    ResearchTool,
    ResearchToolError,
    capability,
    frame_reply,
    start_run,
    wiki_coverage,
)
from hai_research.verdict import Verdict
from tests.test_skills import seeded  # noqa: F401


class Spy:
    """The transport seam: a run is "started" by recording the question."""

    def __init__(self, error: str = "") -> None:
        self.questions: list[str] = []
        self.error = error

    def __call__(self, question: str) -> str:
        if self.error:
            raise ResearchToolError(self.error)
        self.questions.append(question)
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


def test_a_covered_question_answers_can_without_a_run(tool, tmp_path: Path):
    spy = Spy()
    result = tool(spy).execute(question="write a readme for this repository")
    assert result.success
    assert "crafting-readmes" in result.content
    assert spy.questions == []
    row = json.loads((tmp_path / "verdicts.jsonl").read_text().splitlines()[-1])
    assert row["verdict"] == Verdict.CAN.value
    assert any(o.startswith("wiki_rows=") for o in row["observables"])


def test_an_uncovered_question_starts_one_background_run(tool, tmp_path: Path):
    spy = Spy()
    result = tool(spy).execute(question="what changed in the caddy reverse proxy config")
    assert result.success
    assert spy.questions == ["what changed in the caddy reverse proxy config"]
    assert "minutes" in result.content
    row = json.loads((tmp_path / "verdicts.jsonl").read_text().splitlines()[-1])
    assert row["verdict"] == Verdict.ESCALATE.value


def test_a_refused_run_is_reported_not_swallowed(tool):
    result = tool(Spy(error="a research run is already going")).execute(
        question="what is a caddy reverse proxy"
    )
    assert not result.success
    assert "already going" in result.content


def test_an_empty_question_never_reaches_the_surface(tool):
    spy = Spy()
    assert not tool(spy).execute(question="   ").success
    assert not tool(spy).execute(question="q" * 501).success
    assert spy.questions == []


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
    """Against a loopback stand-in for hai-surface: bearer token in, one frame out."""
    serve = pytest.importorskip("websockets.sync.server").serve
    monkeypatch.setattr("hai_research.plugin.read_token", lambda: "s3cret")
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
            assert start_run("why", url=f"ws://127.0.0.1:{port}", timeout=5) == "why"
        finally:
            server.shutdown()
            thread.join(timeout=2)

    assert seen["auth"] == "Bearer s3cret"
    assert seen["sent"] == {"type": "research.run", "question": "why"}


def test_a_dead_surface_is_one_message(monkeypatch):
    monkeypatch.setattr("hai_research.plugin.read_token", lambda: "s3cret")
    with pytest.raises(ResearchToolError, match="did not take the run"):
        start_run("why", url="ws://127.0.0.1:1", timeout=2)
