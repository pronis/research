"""Dispatch: a fresh agent per task, exactly one skill in context, pinned blocks, router model."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest
from openjarvis.intelligence.model_catalog import register_builtin_models

from hai_research.dispatch import Dispatcher, DispatchError, Launch, assemble, managed_agent_runner
from hai_research.skills import Library
from hai_research.verdict import Task, decide
from tests.test_skills import seeded  # noqa: F401

TOOLS = frozenset({"git_tool", "file_read"})


class FakeRunner:
    def __init__(self):
        self.launches: list[Launch] = []

    def __call__(self, launch: Launch) -> dict:
        self.launches.append(launch)
        return {"agent": launch.agent_name, "status": "done"}


@pytest.fixture
def library(seeded: Path) -> Library:  # noqa: F811
    return Library.load(seeded)


def test_launch_carries_exactly_one_skill_as_pinned_blocks(library: Library):
    d = decide(Task("a1", "commit this work in git"), library, allowed_tools=TOOLS)
    launch = assemble(d, library, working_set="branch: main")
    assert launch.skills_loaded == ("commit-work",)
    identity, task = launch.messages
    assert identity == {"role": "system", "name": "identity", "content": library.decider.strip()}
    assert task["name"] == "task" and task["role"] == "user"
    assert task["content"].startswith("# Skill: commit-work\nDo the thing.")
    assert "# Task\ncommit this work in git" in task["content"]
    assert task["content"].endswith("# Working set\nbranch: main")
    for other in ("crafting-readmes", "review-diff"):
        assert other not in task["content"]
    assert launch.tools == ("git_tool",)


def test_router_binding_picks_the_model(library: Library):
    # The Router sizes candidates through OpenJarvis's model registry, so the
    # catalog must be loaded — the same call the engine makes at boot.
    register_builtin_models()
    d = decide(Task("a2", "write a readme for this repository"), library, allowed_tools=TOOLS)
    assert assemble(d, library, candidates=["qwen3:0.6b", "qwen3:8b"]).model == "local-large"
    d = decide(Task("a3", "review this diff for bugs"), library, allowed_tools=TOOLS)
    assert assemble(d, library, candidates=["qwen3:8b", "qwen3:0.6b"]).model == "qwen3:0.6b"
    assert assemble(d, library).model == "local"


def test_only_a_can_verdict_dispatches(library: Library):
    d = decide(Task("a4", "configure caddy", docs=("http://d",)), library, allowed_tools=TOOLS)
    with pytest.raises(DispatchError, match="learn-first, not can"):
        assemble(d, library)


def test_next_task_is_the_next_fresh_agent(library: Library):
    runner = FakeRunner()
    dispatcher = Dispatcher(library, runner)
    first = decide(Task("a5", "commit this work in git"), library, allowed_tools=TOOLS)
    second = decide(Task("a6", "review this diff for bugs"), library, allowed_tools=TOOLS)
    assert dispatcher.run(first)["agent"] == "task-a5"
    assert dispatcher.run(second)["agent"] == "task-a6"
    one, two = runner.launches
    assert one.agent_name != two.agent_name
    assert one.skills_loaded == ("commit-work",) and two.skills_loaded == ("review-diff",)
    # No history crosses over: each launch is identity + task, nothing from the last run.
    assert len(two.messages) == 2
    assert "commit" not in two.messages[1]["content"]


class CoreHandler(BaseHTTPRequestHandler):
    """A fake OpenJarvis core: create a managed agent, run it once."""

    calls: list[tuple[str, dict]] = []

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        if self.headers.get("Authorization") != "Bearer local-secret":
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b"{}")
            return
        CoreHandler.calls.append((self.path, body))
        answer = {"id": "ag1"} if self.path == "/v1/managed-agents" else {"status": "ran"}
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(answer).encode())

    def log_message(self, *args):
        pass


def test_managed_agent_runner_creates_then_runs_one_agent(library: Library, make_server):
    CoreHandler.calls = []
    d = decide(Task("a7", "commit this work in git"), library, allowed_tools=TOOLS)
    with make_server(CoreHandler) as base:
        result = managed_agent_runner(base, token="local-secret")(assemble(d, library))
        with pytest.raises(DispatchError, match="did not answer"):
            managed_agent_runner(base, token="wrong")(assemble(d, library))
    assert result == {"status": "ran"}
    (create_path, create), (run_path, _) = CoreHandler.calls
    assert create_path == "/v1/managed-agents" and run_path == "/v1/managed-agents/ag1/run"
    assert create["name"] == "task-a7"
    assert create["config"]["skills"] == ["commit-work"]
    assert create["config"]["tools"] == ["git_tool"]
    assert create["config"]["system_prompt"] == library.decider.strip()
    # Core-direct: the "name" tags that mark identity/task for hai-context's proxy
    # (policy.section_of) never reach the wire — this endpoint is not the proxy.
    assert set(create["config"]) == {"model", "system_prompt", "instruction", "tools", "skills"}
