"""The module name the engine's plugin loader imports: ``hai_research.plugin``.

Importing it registers the `research` tool in ``ToolRegistry``. Add it to the
engine's config as::

    [plugins]
    modules = ["hai_research.plugin"]

The tool answers in one round trip and never blocks the turn. It asks
hai-surface's gateway on :18700 to run `hai-research ask`; that gateway already
owns the one-run-at-a-time slot and broadcasts the finished page to every
attached body as an `a2ui.panel`, so nothing here re-implements either. Before
paying for a web run it asks `verdict.decide`: a question the installed skill
library already covers answers `can` and stops.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

from .skills import Library, LibraryError, tokens
from .verdict import Decision, Task, Verdict, audit_line, decide
from .wiki import Wiki

logger = logging.getLogger(__name__)

# Nothing here may import `.cli` or `.synth`, and that is the load-bearing
# constraint of this module rather than a style preference. This file is
# imported by the *engine's* venv, which has openjarvis and nothing of this
# lane's — the first thing down that chain is `.fetch`, which needs trafilatura.
# An ImportError here is not loud: `load_plugins` logs it and carries on, so the
# tool would simply never appear and no turn would ever know why. The run itself
# happens in hai-surface's process, which does have the whole library; what
# crosses to this side is a question, a token and a socket. The three values
# below are therefore restated rather than imported, and
# `test_plugin.py::test_the_engine_side_constants_match_the_lane_they_mirror`
# is what keeps them honest.
#: `cli.MAX_QUESTION_CHARS`.
MAX_QUESTION_CHARS = 500
#: `synth.DEFAULT_MAX_SOURCES` and `synth.MAX_SOURCES`.
DEFAULT_SOURCES = 3
MAX_SOURCES = 12
#: `cli.DEFAULT_WIKI`, resolved from this file rather than from cli.py's
#: REPO_ROOT — both sit one directory apart inside the same package.
DEFAULT_WIKI = Path(__file__).resolve().parents[2] / "var" / "review" / "wiki"
#: `synth.token_path`'s pair: this lane's own principal, and the pre-migration
#: shared file behind it.
TOKEN_DIR = "~/.config/hai/tokens"
TOKEN_LEGACY = "~/.config/hai/token"
PRINCIPAL = "research"

#: hai-surface's gateway (Spec 1), the only process that both runs the CLI and
#: can reach the open surfaces.
DEFAULT_SURFACE = "ws://127.0.0.1:18700"
#: Where `seed/install.sh` puts the library the verdict reads.
DEFAULT_SKILLS = Path("~/.agents/skills")
#: One JSON line per verdict, beside the wiki the run writes into.
DEFAULT_AUDIT = DEFAULT_WIKI.parent / "verdicts.jsonl"
#: Long enough for the gateway's opening snapshot, short enough to stay inside
#: a turn: the run itself happens after this call returns.
HANDSHAKE_S = 15.0


class ResearchToolError(RuntimeError):
    """The run could not be started. Never raised for a run that failed later."""


def token_path() -> Path:
    """This lane's token file, or the shared one on a box predating the split."""
    own = Path(TOKEN_DIR).expanduser() / PRINCIPAL
    return own if own.is_file() else Path(TOKEN_LEGACY).expanduser()


def read_token() -> str:
    return token_path().read_text().strip()


def wiki_coverage(wiki_root: Path = DEFAULT_WIKI) -> Callable[[str], int]:
    """Pages whose slug shares a word with the question — the `wiki_rows` observable."""

    def coverage(text: str) -> int:
        wanted = set(tokens(text))
        if not wanted:
            return 0
        wiki = Wiki(wiki_root)
        return sum(1 for slug in wiki.slugs() if wanted & set(tokens(slug.replace("-", " "))))

    return coverage


def capability(
    question: str,
    *,
    skills_root: Path = DEFAULT_SKILLS,
    wiki_root: Path = DEFAULT_WIKI,
    allowed_tools: frozenset[str] = frozenset(),
    needs_tools: frozenset[str] = frozenset(),
    docs: tuple[str, ...] = (),
    exclude: frozenset[str] = frozenset(),
) -> Decision | None:
    """The verdict for this question, or None when no library is installed.

    ``allowed_tools`` is the caller's, and empty by default: a skill that
    declares required capabilities escalates to a web run rather than being
    claimed as covered.
    """
    # ponytail: empty allow-list, because a manifest's capability names
    # (`filesystem:write`) and the engine's tool names (`file_write`) are
    # different namespaces and no lane owns the mapping. Pass the real set in
    # once one does.
    try:
        library = Library.load(skills_root)
    except LibraryError as exc:
        logger.info("no skill library at %s (%s) — verdict skipped", skills_root, exc)
        return None
    return decide(
        Task(id="research", text=question, needs_tools=needs_tools, docs=docs),
        library,
        allowed_tools=allowed_tools,
        coverage=wiki_coverage(wiki_root),
        exclude=exclude,
    )


def record(decision: Decision, *, path: Path = DEFAULT_AUDIT) -> None:
    """Append the audit row. A store that cannot be written is logged, never fatal."""
    line = audit_line(decision)
    logger.info("research verdict %s", line)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError as exc:
        logger.warning("verdict audit not written to %s: %s", path, exc)


def frame_reply(raw: str | bytes) -> tuple[bool, str] | None:
    """(started, detail) for a frame that answers `research.run`, None for any other.

    The gateway opens with a snapshot and keeps emitting; only these two names
    are an answer to the request this tool just sent.
    """
    try:
        message = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(message, dict):
        return None
    name = message.get("name")
    value = message.get("value")
    value = value if isinstance(value, dict) else {}
    if name == "research.started":
        return True, str(value.get("question") or "")
    if name == "research.error":
        return False, str(value.get("error") or "the surface refused the run")
    return None


def start_run(
    question: str,
    sources: int = DEFAULT_SOURCES,
    *,
    url: str = DEFAULT_SURFACE,
    timeout: float = HANDSHAKE_S,
) -> str:
    """Hand the question to hai-surface and return once it says the run started."""
    from websockets.sync.client import connect  # openjarvis's own dependency

    try:
        token = read_token()
    except OSError as exc:
        raise ResearchToolError(str(exc)) from exc
    try:
        # max_size off: the gateway's opening snapshot carries the whole
        # activity feed and a big one would close the socket mid-handshake.
        with connect(
            url,
            additional_headers={"Authorization": f"Bearer {token}"},
            open_timeout=timeout,
            max_size=None,
        ) as socket:
            socket.send(
                json.dumps({"type": "research.run", "question": question, "sources": sources})
            )
            while True:
                reply = frame_reply(socket.recv(timeout=timeout))
                if reply is None:
                    continue
                started, detail = reply
                if not started:
                    raise ResearchToolError(detail)
                return detail
    except ResearchToolError:
        raise
    except Exception as exc:  # noqa: BLE001 - a dead surface is one message, not a traceback
        raise ResearchToolError(f"hai-surface at {url} did not take the run: {exc}") from exc


@ToolRegistry.register("research")
class ResearchTool(BaseTool):
    """Research a question on the web and write a cited wiki page, in the background."""

    tool_id = "research"

    def __init__(
        self,
        *,
        start: Callable[[str, int], str] = start_run,
        skills_root: Path = DEFAULT_SKILLS,
        wiki_root: Path = DEFAULT_WIKI,
        audit: Path = DEFAULT_AUDIT,
        allowed_tools: frozenset[str] = frozenset(),
    ) -> None:
        self._start = start
        self._skills_root = skills_root
        self._wiki_root = wiki_root
        self._audit = audit
        self._allowed_tools = allowed_tools

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="research",
            description=(
                "Research a question on the web and write a cited wiki page."
                " Returns immediately: the run takes minutes and its page appears"
                " on the open surfaces when it is done."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": (
                            f"The question to research, up to {MAX_QUESTION_CHARS} characters."
                        ),
                    },
                    "sources": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_SOURCES,
                        "description": (
                            f"How many web pages to read, 1-{MAX_SOURCES} (default"
                            f" {DEFAULT_SOURCES}). Each adds about a minute; ask for more"
                            " when the question is broad or the sources may disagree."
                        ),
                    },
                },
                "required": ["question"],
            },
            category="memory",
        )

    def execute(self, **params: Any) -> ToolResult:
        question = str(params.get("question") or "").strip()
        if not question:
            return self._fail("no question given")
        if len(question) > MAX_QUESTION_CHARS:
            return self._fail(f"question is over {MAX_QUESTION_CHARS} characters")
        raw_sources = params.get("sources")
        try:
            # A model often sends "5" for 5; a bool is an int to Python, never a count.
            sources = DEFAULT_SOURCES if raw_sources is None else int(raw_sources)
        except (TypeError, ValueError):
            sources = 0
        if isinstance(raw_sources, bool) or not 1 <= sources <= MAX_SOURCES:
            return self._fail(f"sources must be a whole number from 1 to {MAX_SOURCES}")

        decision = capability(
            question,
            skills_root=self._skills_root,
            wiki_root=self._wiki_root,
            allowed_tools=self._allowed_tools,
        )
        if decision is not None:
            record(decision, path=self._audit)
            if decision.verdict is Verdict.CAN:
                return ToolResult(
                    tool_name=self.tool_id,
                    content=(
                        f"No web run: the installed skill {decision.skill!r} already covers"
                        f" this (score {decision.score:.2f}). Follow that skill instead."
                    ),
                    success=True,
                )
        try:
            self._start(question, sources)
        except ResearchToolError as exc:
            return self._fail(str(exc))
        verdict = decision.verdict.value if decision is not None else "no library"
        # The run has only started, so these words are the whole reply: the engine
        # ends the turn on them (`ends_turn`) rather than letting the model narrate
        # findings that do not exist yet.
        return ToolResult(
            tool_name=self.tool_id,
            content=(
                f"Researching {question!r} from {sources} sources (verdict: {verdict})."
                " It takes a few minutes; the finished page arrives here as a panel"
                " and on the research page."
            ),
            success=True,
            metadata={"ends_turn": True},
        )

    def _fail(self, message: str) -> ToolResult:
        return ToolResult(tool_name=self.tool_id, content=message, success=False)


__all__ = ["ResearchTool", "ResearchToolError", "capability", "start_run"]
