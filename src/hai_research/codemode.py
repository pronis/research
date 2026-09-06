"""Code Mode: one generated program instead of N tool-JSON round-trips.

The dsh idea, taken for local models. A slow local model bleeds a full
prompt-decode cycle per tool call; here it writes one short python program and
an allow-list of the tool APIs that program may call, and gets the answer back
once.

This is a **broker**, not a reuse of OpenJarvis's sandbox — that sandbox has no
tool-callback channel, so "the tools still route through dispatch" would have
nowhere to route. The program runs in a subprocess holding no tool objects, no
network, and no reading, writing or listing of any path outside its working
directory (``_codemode_child.py``); its only opening is an RPC channel of JSON
lines back to this process, and every line is routed through the real
``ToolExecutor``, so capabilities, taint and the approval gate apply to each
inner call exactly as they would to a call the model made itself. The
allow-list narrows that further and is re-checked here, never trusted from the
child. ``os.stat`` has no CPython audit event, so metadata about a path
outside the workdir stays reachable no matter what the hook denies.

The tool itself is ``requires_confirmation=True``: whatever the program does,
running one is arbitrary code execution and the owner says yes to it once.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolCall, ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

CHILD = Path(__file__).with_name("_codemode_child.py")

DEFAULT_TIMEOUT = 60.0
DEFAULT_MAX_CALLS = 32

# What the model is told the program may assume. Kept short on purpose: it is
# loaded into every context that carries the tool.
USAGE = (
    "Write a short Python program. Call a tool as tools.<name>(argument=...) "
    "(or tools.call('<name>', argument=...)); it returns the tool's text result "
    "and raises ToolError if the call is refused or fails. Assign the answer to "
    "`result`. No network, no filesystem outside the working directory, and no "
    "tool outside the `tools` allow-list you pass."
)


class CodeModeError(Exception):
    """The program could not be run at all — not a program that failed."""


# What the broker hands a tool call to. The real one goes through
# ``ToolExecutor.execute``; tests pass a fake of the same shape.
Dispatch = Callable[[str, dict], ToolResult]


@dataclass(frozen=True)
class Call:
    tool: str
    arguments: dict
    ok: bool
    content: str


@dataclass(frozen=True)
class ProgramResult:
    ok: bool
    result: object = None
    stdout: str = ""
    error: str = ""
    calls: tuple[Call, ...] = ()

    @property
    def summary(self) -> str:
        if not self.ok:
            return self.error
        return json.dumps({"result": self.result, "stdout": self.stdout}, default=repr)


def executor_dispatch(executor) -> Dispatch:
    """Route a program's tool call through the agent's own ``ToolExecutor``."""

    def dispatch(name: str, arguments: dict) -> ToolResult:
        return executor.execute(
            ToolCall(
                id=f"code-mode-{uuid.uuid4().hex[:8]}",
                name=name,
                arguments=json.dumps(arguments),
            )
        )

    return dispatch


@dataclass
class Broker:
    """Runs one program at a time and answers its tool calls."""

    dispatch: Dispatch
    permitted: frozenset[str] | None = None
    timeout: float = DEFAULT_TIMEOUT
    max_calls: int = DEFAULT_MAX_CALLS

    def run(
        self, program: str, allowed: Iterable[str], *, workdir: Path | None = None
    ) -> ProgramResult:
        names = frozenset(allowed)
        if self.permitted is not None and not names <= self.permitted:
            outside = ", ".join(sorted(names - self.permitted))
            raise CodeModeError(f"tools outside this agent's permitted set: {outside}")
        if workdir is not None:
            return self._run(program, names, Path(workdir))
        scratch = Path(tempfile.mkdtemp(prefix="code-mode-"))
        try:
            return self._run(program, names, scratch)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    def _run(self, program: str, names: frozenset[str], workdir: Path) -> ProgramResult:
        workdir.mkdir(parents=True, exist_ok=True)
        child = subprocess.Popen(  # noqa: S603 - fixed argv, our own harness
            [sys.executable, "-I", "-B", str(CHILD)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(workdir),
            text=True,
            env={"PATH": os.defpath, "HOME": str(workdir), "TMPDIR": str(workdir)},
        )
        # Python cannot interrupt a program stuck in a loop; killing the
        # process is the only budget that actually holds.
        watchdog = threading.Timer(self.timeout, child.kill)
        watchdog.start()
        try:
            return self._pump(child, program, names, workdir)
        finally:
            watchdog.cancel()
            child.kill()
            child.wait(timeout=5)

    def _pump(
        self,
        child: subprocess.Popen,
        program: str,
        names: frozenset[str],
        workdir: Path,
    ) -> ProgramResult:
        calls: list[Call] = []
        request = {"program": program, "allowed": sorted(names), "workdir": str(workdir)}
        child.stdin.write(json.dumps(request) + "\n")
        child.stdin.flush()
        while True:
            line = child.stdout.readline()
            if not line:
                stderr = (child.stderr.read() or "").strip()[-500:]
                return ProgramResult(
                    ok=False,
                    error=f"the program ended without a result (timeout or crash): {stderr}",
                    calls=tuple(calls),
                )
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                return ProgramResult(
                    ok=False,
                    error=f"malformed reply from the program (not JSON): {line.strip()[:200]!r}",
                    calls=tuple(calls),
                )
            if not isinstance(message, dict):
                shown = line.strip()[:200]
                return ProgramResult(
                    ok=False,
                    error=f"malformed reply from the program (not a JSON object): {shown!r}",
                    calls=tuple(calls),
                )
            if message.get("done"):
                return ProgramResult(
                    ok=bool(message.get("ok")),
                    result=message.get("result"),
                    stdout=message.get("stdout", ""),
                    error=message.get("error", ""),
                    calls=tuple(calls),
                )
            call = self.route(message, names, len(calls))
            calls.append(call)
            child.stdin.write(json.dumps({"ok": call.ok, "content": call.content}) + "\n")
            child.stdin.flush()

    def route(self, message: dict, names: frozenset[str], made: int) -> Call:
        """Answer one RPC line. The child's own checks are never trusted here."""
        name = str(message.get("tool", ""))
        arguments = message.get("arguments")
        if not isinstance(arguments, dict):
            return Call(name, {}, False, "arguments must be a JSON object")
        if name not in names:
            return Call(name, arguments, False, f"tool '{name}' is not in the program's allow-list")
        if made >= self.max_calls:
            return Call(name, arguments, False, f"call budget of {self.max_calls} is spent")
        result = self.dispatch(name, arguments)
        return Call(name, arguments, bool(result.success), str(result.content))


class CodeModeTool(BaseTool):
    """The registered tool. Arbitrary code execution, so it asks every time."""

    tool_id = "code_mode"

    def __init__(
        self,
        dispatch: Dispatch,
        *,
        permitted: Iterable[str] | None = None,
        workdir: Path | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        max_calls: int = DEFAULT_MAX_CALLS,
    ) -> None:
        self.broker = Broker(
            dispatch=dispatch,
            permitted=None if permitted is None else frozenset(permitted),
            timeout=timeout,
            max_calls=max_calls,
        )
        self._workdir = Path(workdir) if workdir is not None else None

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="code_mode",
            description=(
                "Run one Python program that calls several tools, instead of one "
                f"tool call per step. {USAGE}"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "program": {"type": "string", "description": "The Python program to run."},
                    "tools": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Names of the tools this program may call.",
                    },
                },
                "required": ["program", "tools"],
            },
            category="code",
            requires_confirmation=True,
            timeout_seconds=self.broker.timeout + 10.0,
            required_capabilities=["code:execute"],
        )

    def execute(self, **params) -> ToolResult:
        program = params.get("program") or ""
        allowed = params.get("tools") or ()
        if isinstance(allowed, str):
            allowed = [allowed]
        try:
            outcome = self.broker.run(program, allowed, workdir=self._workdir)
        except CodeModeError as exc:
            return ToolResult(tool_name="code_mode", content=str(exc), success=False)
        return ToolResult(
            tool_name="code_mode",
            content=outcome.summary,
            success=outcome.ok,
            metadata={
                "calls": [
                    {"tool": c.tool, "arguments": c.arguments, "ok": c.ok} for c in outcome.calls
                ],
                "stdout": outcome.stdout,
            },
        )


def register(dispatch: Dispatch, *, key: str = "code_mode", **options) -> CodeModeTool:
    """Put Code Mode in OpenJarvis's ``ToolRegistry`` — no upstream edit needed."""
    tool = CodeModeTool(dispatch, **options)
    ToolRegistry.register_value(key, tool)
    return tool
