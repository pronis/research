"""Stage B: compress S2's interview transcript into a Skill-shaped triple.

The Minimal Instruction Layer research (§120) sets the actual bar here: the
output is not "the shortest string" but "the shortest string that still fully
unpacks on a model with weak priors about the phrase." A short label alone
gambles on the local model already knowing what that exact phrase means; a
name paired with a one-line description that spells the label out does not.
So this pass never emits a bare name — every triple carries a `name`, a
`description` that stands on its own without the name, and a short `body`,
mirroring the same three-tier shape `skills.py` already reads off `SKILL.md`
frontmatter (name + description + markdown body).

This is an LLM turn, not mechanical distillation: `interview._distill` already
organizes the raw transcript under question ids without compressing it, and
that stays this module's only input — the compression itself has to read the
owner's actual words and judge what the durable instruction is, which no
regex or template can do. The model is reached the same way every other
research-stack pass reaches it: through `synth.proxy_chat`, the mockable seam
behind the context proxy (`:18701`), never directly — tests inject a fake
`ChatFn` and never touch a socket.

The reader of this record is pronis `background/dispatch.py`: it folds the
rendered triple (``render_for_task``) into the same ``name: "task"`` message
the skill and task text already share, so context's policy (`pinned`, 10% budget, never
evicted) picks it up for free. Nothing here decides *when* that write-back
happens — no first-boot trigger, no hook into `scientist/__main__.py`'s
automatic phase list. This module is invoked on its own (``pronis-distill``,
alongside `pronis-interview`, `pronis-plan`, `pronis-bench-bridge` in the same
scientist CLI family) until the owner decides where in setup it fires.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from research.synth import ChatFn, SynthError, proxy_chat

from .interview import STATUS_ANSWERED, IntentBrief

_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$")
_NAME_CHARS = re.compile(r"[^a-z0-9]+")

SYSTEM_PROMPT = (
    "You compress a requirements interview transcript into a Skill-shaped "
    "instruction: a name, a description, and a short body.\n"
    "The description is not a shorter name. It must fully unpack the label "
    "in one sentence for a model that has never seen this exact phrase "
    "before — assume a weak prior, never a shared shorthand.\n"
    "The body is a short paragraph: what it should do, what it must not do, "
    "drawn only from the transcript's own answers.\n"
    "Reply with one JSON object, no prose, no code fence: "
    '{"name": "kebab-case-slug", "description": "one full sentence", '
    '"body": "a short paragraph"}'
)


class DistillError(Exception):
    """The transcript could not be compressed into a usable triple."""


@dataclass(frozen=True)
class Triple:
    """The Skill-shaped output: a name, a description that stands alone, a body."""

    name: str
    description: str
    body: str

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name, "description": self.description, "body": self.body}


def _slugify(text: str, *, limit: int = 60) -> str:
    return _NAME_CHARS.sub("-", text.lower()).strip("-")[:limit].strip("-")


def build_prompt(brief: IntentBrief) -> list[dict[str, str]]:
    """The interview transcript, verbatim Q/A pairs — no pre-compression to distill from."""
    lines = [
        f"Q: {answer.question_text}\n"
        f"A: {answer.response if answer.status == STATUS_ANSWERED else '(skipped)'}"
        for answer in brief.answers
    ]
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "\n\n".join(lines)},
    ]


def parse_triple(reply: str) -> Triple:
    """Read the model's JSON. A shape we cannot read, or a label with no unpack, is an error."""
    try:
        data = json.loads(_FENCE.sub("", reply.strip()))
    except ValueError as exc:
        raise DistillError(f"model reply was not JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise DistillError("model reply was not a JSON object")
    name = _slugify(str(data.get("name", "")))
    description = str(data.get("description", "")).strip()
    body = str(data.get("body", "")).strip()
    if not name:
        raise DistillError("model reply carried no usable name")
    if not description:
        raise DistillError("model reply carried no description — the label alone is never enough")
    if _slugify(description) == name:
        raise DistillError("description just restates the name — it must unpack the label (§120)")
    if not body:
        raise DistillError("model reply carried no body")
    return Triple(name=name, description=description, body=body)


def distill(brief: IntentBrief, *, chat: ChatFn = proxy_chat) -> Triple:
    """Stage B: the transcript in, one LLM turn, a name/description/body triple out."""
    if not any(answer.status == STATUS_ANSWERED for answer in brief.answers):
        raise DistillError("intent brief has no answered question to distill")
    try:
        reply = chat(build_prompt(brief))
    except SynthError as exc:
        raise DistillError(f"could not reach the model: {exc}") from exc
    return parse_triple(reply)


def render_for_task(triple: Triple) -> str:
    """The triple as pronis `background/dispatch.py` folds it into the pinned task message."""
    return f"{triple.name}: {triple.description}\n\n{triple.body}"


def write_record(triple: Triple, json_path: Path) -> None:
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(triple.to_dict(), indent=2, sort_keys=True) + "\n", "utf-8")


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="pronis-distill",
        description="Stage B: compress an intent brief into a Skill-shaped name/description/body.",
    )
    parser.add_argument("--intent", type=Path, required=True, help="S2's intent.json")
    parser.add_argument("--json-out", default=Path("var/triple.json"), type=Path)
    args = parser.parse_args(argv)

    raw: dict[str, Any] = json.loads(args.intent.read_text(encoding="utf-8"))
    from .interview import Answer

    brief = IntentBrief(
        generated_at=str(raw.get("generated_at", "")),
        answers=tuple(Answer(**a) for a in raw.get("answers", [])),
        distillation=dict(raw.get("distillation") or {}),
    )
    triple = distill(brief)
    write_record(triple, args.json_out)
    print(f"wrote {triple.name!r} ({args.json_out})")
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
