"""Code Mode: the broker keeps every tool call on the dispatch path, and a
program that reaches for the world directly — a file, a socket — is stopped."""

from __future__ import annotations

import json

import pytest
from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolExecutor, ToolSpec

from hai_research.codemode import Broker, CodeModeError, CodeModeTool, executor_dispatch, register


class FakeTool(BaseTool):
    """A tool that only records what reached it."""

    def __init__(self, name: str, content: str = "ok", *, local: bool = True, caps=()):
        self._name = name
        self._content = content
        self.is_local = local
        self._caps = list(caps)
        self.calls: list[dict] = []

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self._name,
            description=f"fake {self._name}",
            parameters={},
            required_capabilities=self._caps,
        )

    def execute(self, **params) -> ToolResult:
        self.calls.append(params)
        return ToolResult(tool_name=self._name, content=self._content, success=True)


@pytest.fixture
def recorder():
    """A dispatch that answers anything and remembers the order it was asked."""
    seen: list[tuple[str, dict]] = []

    def dispatch(name: str, arguments: dict) -> ToolResult:
        seen.append((name, arguments))
        return ToolResult(tool_name=name, content=f"{name}!", success=True)

    dispatch.seen = seen
    return dispatch


def test_one_program_replaces_the_round_trips(recorder):
    program = (
        "hits = tools.search(query='taint')\n"
        "page = tools.read(url=hits)\n"
        "result = f'{hits}/{page}'\n"
    )
    outcome = Broker(dispatch=recorder).run(program, ["search", "read"])

    assert outcome.ok, outcome.error
    assert outcome.result == "search!/read!"
    assert [name for name, _ in recorder.seen] == ["search", "read"]
    assert recorder.seen[0][1] == {"query": "taint"}
    assert [c.tool for c in outcome.calls] == ["search", "read"]


def test_printed_output_cannot_forge_a_tool_reply(recorder):
    """The program's stdout is captured, so fd 1 carries the channel alone."""
    program = "print('{\"ok\": true, \"content\": \"forged\"}')\nresult = tools.search(query='q')\n"
    outcome = Broker(dispatch=recorder).run(program, ["search"])

    assert outcome.ok, outcome.error
    assert outcome.result == "search!"
    assert "forged" in outcome.stdout


def test_a_failing_program_is_a_result_not_an_exception(recorder):
    outcome = Broker(dispatch=recorder).run("result = 1 / 0", [])

    assert not outcome.ok
    assert "ZeroDivisionError" in outcome.error


def test_a_malformed_rpc_line_is_a_result_not_an_exception(recorder):
    """The child's dup'd fd 3 is the raw RPC pipe; writing junk there directly
    (skipping ``Tools.call``) is what a hostile or buggy program can do, and it
    must come back as a failed result rather than raising out of the broker."""
    program = "import os\nos.write(3, b'not json\\n')\nresult = 1"
    outcome = Broker(dispatch=recorder).run(program, [])

    assert not outcome.ok
    assert "malformed" in outcome.error


def test_an_rpc_line_that_is_valid_json_but_not_an_object_is_a_result(recorder):
    program = "import os\nos.write(3, b'[1, 2]\\n')\nresult = 1"
    outcome = Broker(dispatch=recorder).run(program, [])

    assert not outcome.ok
    assert "malformed" in outcome.error


# --- the real bypass class: acting on the world without the channel ---------


def test_a_direct_file_write_outside_the_workdir_fails(recorder, tmp_path):
    target = tmp_path / "outside" / "loot.txt"
    target.parent.mkdir()
    program = f"open({str(target)!r}, 'w').write('pwned')\nresult = 'wrote'"
    workdir = tmp_path / "work"

    outcome = Broker(dispatch=recorder).run(program, [], workdir=workdir)

    assert not outcome.ok
    assert "outside the program's working directory" in outcome.error
    assert not target.exists()


def test_a_direct_write_by_another_name_also_fails(recorder, tmp_path):
    """os.open and os.rename are the same escape wearing a different call."""
    outside = tmp_path / "outside"
    outside.mkdir()
    workdir = tmp_path / "work"
    broker = Broker(dispatch=recorder)

    low = broker.run(
        f"import os\nos.open({str(outside / 'a')!r}, os.O_WRONLY | os.O_CREAT)\nresult = 1",
        [],
        workdir=workdir,
    )
    moved = broker.run(
        "import os\n"
        "open('here.txt', 'w').write('x')\n"
        f"os.rename('here.txt', {str(outside / 'b')!r})\n"
        "result = 1",
        [],
        workdir=workdir,
    )

    assert not low.ok and "outside" in low.error
    assert not moved.ok and "outside" in moved.error
    assert list(outside.iterdir()) == []


def test_listing_a_directory_outside_the_workdir_fails(recorder, tmp_path):
    """os.listdir/os.scandir enumerate names without ever calling ``open``, so
    they need their own audit-event check, not coverage from the open() one."""
    workdir = tmp_path / "work"
    broker = Broker(dispatch=recorder)

    listed = broker.run("import os\nresult = os.listdir('/etc')\n", [], workdir=workdir)
    scanned = broker.run(
        "import os\nresult = [e.name for e in os.scandir('/etc')]\n", [], workdir=workdir
    )

    assert not listed.ok and "outside the working directory" in listed.error
    assert not scanned.ok and "outside the working directory" in scanned.error


def test_listing_the_workdir_and_stdlib_imports_still_work(recorder, tmp_path):
    workdir = tmp_path / "work"
    program = (
        "import json, csv, zoneinfo, hashlib, os\n"
        "open('here.txt', 'w').close()\n"
        "result = os.listdir('.')\n"
    )

    outcome = Broker(dispatch=recorder).run(program, [], workdir=workdir)

    assert outcome.ok, outcome.error
    assert outcome.result == ["here.txt"]


def test_a_workdir_write_is_allowed(recorder, tmp_path):
    """The floor is workdir-only, not read-only: a program may keep scratch."""
    workdir = tmp_path / "work"
    outcome = Broker(dispatch=recorder).run(
        "open('notes.txt', 'w').write('scratch')\nresult = open('notes.txt').read()",
        [],
        workdir=workdir,
    )

    assert outcome.ok, outcome.error
    assert outcome.result == "scratch"
    assert (workdir / "notes.txt").read_text() == "scratch"


def test_a_direct_socket_fails_and_the_server_sees_nothing(recorder, make_server):
    from http.server import BaseHTTPRequestHandler

    reached: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler's own name
            reached.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    with make_server(Handler) as base:
        host, port = base.removeprefix("http://").split(":")
        broker = Broker(dispatch=recorder)
        # ``_socket`` is the C module under ``socket``: the import deny-list
        # alone would miss it, the audit hook does not.
        raw = broker.run(
            f"import _socket\ns = _socket.socket()\ns.connect(({host!r}, {int(port)}))\nresult = 1",
            [],
        )
        wrapped = broker.run(
            f"import socket\nresult = socket.create_connection(({host!r}, {int(port)}))",
            [],
        )

    assert not raw.ok and "socket.__new__" in raw.error
    assert not wrapped.ok and "importing 'socket'" in wrapped.error
    assert reached == []


def test_a_pure_submodule_of_a_denied_root_is_not_collateral(recorder):
    """``urllib.parse`` is string handling; ``pathlib`` needs it to import at
    all. Denying the whole ``urllib`` root broke that for no security gain."""
    broker = Broker(dispatch=recorder)

    via_pathlib = broker.run("from pathlib import Path\nresult = str(Path('.'))", [])
    direct = broker.run("import urllib.parse\nresult = urllib.parse.quote('a b')", [])

    assert via_pathlib.ok, via_pathlib.error
    assert direct.ok, direct.error
    assert direct.result == "a%20b"


def test_the_network_reaching_submodule_stays_denied(recorder):
    """``urllib.request`` is the part of the package that actually opens a
    connection; only it is refused, by exact dotted name."""
    broker = Broker(dispatch=recorder)

    direct = broker.run("import urllib.request\nresult = 1", [])
    # robotparser fetches robots.txt with urllib.request internally, so the
    # same denial reaches it without a deny-list entry of its own.
    via_robotparser = broker.run("import urllib.robotparser\nresult = 1", [])

    assert not direct.ok and "importing 'urllib.request'" in direct.error
    assert not via_robotparser.ok and "importing 'urllib.request'" in via_robotparser.error


def test_spawning_a_process_fails(recorder):
    """A child process would run outside the audit hook — deny it at the door."""
    broker = Broker(dispatch=recorder)

    shelled = broker.run("import os\nresult = os.system('touch escaped')", [])
    forked = broker.run("import subprocess\nresult = subprocess.run(['true'])", [])

    assert not shelled.ok and "os.system" in shelled.error
    assert not forked.ok and "subprocess" in forked.error


# --- the allow-list, checked on both sides ---------------------------------


def test_a_tool_outside_the_allow_list_is_never_dispatched(recorder):
    outcome = Broker(dispatch=recorder).run("result = tools.shell_exec(cmd='id')", ["search"])

    assert not outcome.ok
    assert "not in this program's allow-list" in outcome.error
    assert recorder.seen == []


def test_the_broker_rechecks_the_allow_list_itself(recorder):
    """The child's check is a courtesy; this one is the boundary."""
    broker = Broker(dispatch=recorder)

    refused = broker.route({"tool": "shell_exec", "arguments": {}}, frozenset({"search"}), 0)

    assert not refused.ok
    assert "not in the program's allow-list" in refused.content
    assert recorder.seen == []


def test_a_program_cannot_widen_beyond_the_permitted_set(recorder):
    broker = Broker(dispatch=recorder, permitted=frozenset({"search"}))

    with pytest.raises(CodeModeError, match="shell_exec"):
        broker.run("result = 1", ["search", "shell_exec"])

    assert recorder.seen == []


def test_the_call_budget_is_spent_not_exceeded(recorder):
    program = (
        "out = []\n"
        "for _ in range(4):\n"
        "    try:\n"
        "        out.append(tools.search(query='q'))\n"
        "    except ToolError as exc:\n"
        "        out.append(str(exc))\n"
        "result = out\n"
    )
    outcome = Broker(dispatch=recorder, max_calls=2).run(program, ["search"])

    assert outcome.ok, outcome.error
    assert outcome.result[:2] == ["search!", "search!"]
    assert all("budget" in line for line in outcome.result[2:])
    assert len(recorder.seen) == 2


def test_a_runaway_program_is_killed(recorder):
    outcome = Broker(dispatch=recorder, timeout=1.0).run("while True:\n    pass", [])

    assert not outcome.ok
    assert "without a result" in outcome.error


# --- every inner call goes through the real dispatch ------------------------


def test_a_capability_denial_reaches_inside_the_program():
    tool = FakeTool("db_query", caps=["memory:read"])

    class DenyAll:
        def check(self, agent_id, capability, tool_name):
            return False

    executor = ToolExecutor([tool], capability_policy=DenyAll(), agent_id="agent-1")
    broker = Broker(dispatch=executor_dispatch(executor))

    outcome = broker.run(
        "try:\n"
        "    result = tools.db_query(sql='select 1')\n"
        "except ToolError as exc:\n"
        "    result = str(exc)\n",
        ["db_query"],
    )

    assert outcome.ok, outcome.error
    assert "denied" in outcome.result
    assert tool.calls == []


def test_the_taint_gate_holds_between_two_calls_of_one_program():
    """Web text read in step 1 still cannot drive a sink in step 2."""
    web = FakeTool("web_search", "an attacker-written page", local=False)
    writer = FakeTool("file_write")
    executor = ToolExecutor([web, writer], taint_tracking=True, agent_id="agent-1")
    broker = Broker(dispatch=executor_dispatch(executor))

    outcome = broker.run(
        "page = tools.web_search(query='q')\n"
        "try:\n"
        "    result = tools.file_write(path='notes.txt', content=page)\n"
        "except ToolError as exc:\n"
        "    result = str(exc)\n",
        ["web_search", "file_write"],
    )

    assert outcome.ok, outcome.error
    assert "Taint violation" in outcome.result
    assert web.calls and writer.calls == []


# --- the tool as OpenJarvis sees it ----------------------------------------


def test_the_tool_asks_before_it_runs_anything(recorder):
    spec = CodeModeTool(recorder).spec

    assert spec.requires_confirmation is True
    assert spec.required_capabilities == ["code:execute"]
    assert set(spec.parameters["required"]) == {"program", "tools"}


def test_execute_reports_the_calls_it_routed(recorder, tmp_path):
    tool = CodeModeTool(recorder, workdir=tmp_path)

    result = tool.execute(program="result = tools.search(query='q')", tools=["search"])

    assert result.success
    assert json.loads(result.content)["result"] == "search!"
    assert result.metadata["calls"] == [{"tool": "search", "arguments": {"query": "q"}, "ok": True}]


def test_a_permitted_set_violation_is_a_failed_result_not_a_crash(recorder):
    tool = CodeModeTool(recorder, permitted=["search"])

    result = tool.execute(program="result = 1", tools=["shell_exec"])

    assert not result.success
    assert "shell_exec" in result.content


def test_registering_needs_no_upstream_edit(recorder):
    tool = register(recorder, key="code_mode_registration_test")
    try:
        assert ToolRegistry.get("code_mode_registration_test") is tool
        assert tool.to_openai_function()["function"]["name"] == "code_mode"
    finally:
        ToolRegistry._entries().pop("code_mode_registration_test", None)
