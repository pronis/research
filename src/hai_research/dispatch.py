"""Stage 4's dispatch: one fresh managed agent per task, exactly one skill in context.

``assemble`` builds the identity/task messages in the shape hai-context's policy pins
(``name: "identity"`` / ``name: "task"``, read by ``policy.section_of``) — kept so the
Launch is legible and so a future run loop wired onto the proxy can use it unchanged.
Today's runner is core-direct, not proxy-routed: it posts ``system_prompt``/``instruction``
as plain config strings straight to OpenJarvis core's ``/v1/managed-agents``, a
control-plane endpoint the context proxy never fronts (the proxy only parses ``messages``
on a ``/chat/completions`` call, confirmed by posting both shapes through it and reading
back ``GET /v1/context/sessions/{session}``: the managed-agent shape records zero live
tokens and empty sections, the chat-completions shape lands its two messages under
``identity``/``task`` exactly as the policy promises). So the ``name`` tags never reach
the wire, and nothing a managed agent sees is pinned or budgeted by hai-context yet.
The model comes from the Router's skill binding (``model`` outright, else a
``tier`` over the candidate list). Continuity lives in the KB and anneal: a
``Dispatcher`` keeps no messages between tasks, and the next task is the next
fresh agent. The runner is the seam — the real one creates and runs an
OpenJarvis managed agent over HTTP; tests pass a fake.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from openjarvis.learning.routing.candidates import resolve_skill_model

from .skills import Library
from .verdict import Decision, Verdict

DEFAULT_CORE = "http://127.0.0.1:8000"


class DispatchError(Exception):
    """A launch that must not happen, or a runner that did not answer."""


@dataclass(frozen=True)
class Launch:
    agent_name: str
    model: str
    skill: str
    messages: tuple[dict[str, str], ...]
    tools: tuple[str, ...]

    @property
    def skills_loaded(self) -> tuple[str, ...]:
        return (self.skill,)


Runner = Callable[[Launch], dict]


def assemble(
    decision: Decision,
    library: Library,
    *,
    candidates: Sequence[str] = (),
    default_model: str = "local",
    working_set: str = "",
    owner_intent: str = "",
) -> Launch:
    """``owner_intent`` is the scientist lane's Stage B output (see
    ``scientist.distill.render_for_task``): folded into the same ``name: "task"``
    message as the skill and task text, so it is pinned and budgeted exactly like
    the rest of that section — no separate section, no separate policy entry.
    """
    if decision.verdict is not Verdict.CAN or decision.skill is None:
        raise DispatchError(f"task {decision.task.id}: verdict {decision.verdict.value}, not can")
    manifest = library.active[decision.skill]
    task_block = (
        f"# Skill: {manifest.name}\n{manifest.markdown_content.strip()}"
        f"\n\n# Task\n{decision.task.text}"
    )
    if working_set:
        task_block += f"\n\n# Working set\n{working_set}"
    if owner_intent:
        task_block += f"\n\n# Owner intent\n{owner_intent}"
    return Launch(
        agent_name=f"task-{decision.task.id}",
        model=resolve_skill_model(manifest, list(candidates), default=default_model),
        skill=manifest.name,
        messages=(
            {"role": "system", "name": "identity", "content": library.decider.strip()},
            {"role": "user", "name": "task", "content": task_block},
        ),
        tools=tuple(sorted(set(decision.task.needs_tools) | set(manifest.required_capabilities))),
    )


def managed_agent_runner(
    base_url: str = DEFAULT_CORE, *, token: str, timeout: float = 60.0
) -> Runner:
    """Create one managed agent per launch and run it once; the agent is disposable."""

    def _post(path: str, body: dict) -> dict:
        request = urllib.request.Request(
            f"{base_url.rstrip('/')}{path}",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
                return json.loads(response.read() or b"{}")
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise DispatchError(f"core at {base_url} did not answer {path}: {exc}") from exc

    def run(launch: Launch) -> dict:
        identity, task = launch.messages
        agent = _post(
            "/v1/managed-agents",
            {
                "name": launch.agent_name,
                "config": {
                    "model": launch.model,
                    "system_prompt": identity["content"],
                    "instruction": task["content"],
                    "tools": list(launch.tools),
                    "skills": list(launch.skills_loaded),
                },
            },
        )
        return _post(f"/v1/managed-agents/{agent['id']}/run", {})

    return run


@dataclass
class Dispatcher:
    library: Library
    runner: Runner
    candidates: Sequence[str] = ()
    default_model: str = "local"
    launched: list[Launch] = field(default_factory=list)

    def run(self, decision: Decision, *, working_set: str = "") -> dict:
        launch = assemble(
            decision,
            self.library,
            candidates=self.candidates,
            default_model=self.default_model,
            working_set=working_set,
        )
        self.launched.append(launch)
        return self.runner(launch)
