"""The module name the engine's plugin loader imports: ``research.plugin``.

Importing it registers the `research` and `research_private` tools in
``ToolRegistry``, and `vault_find` and `vault_read`, Talk's quick look into the
vault (`vault.py`). Add it to the
engine's config as::

    [plugins]
    modules = ["research.plugin"]

The tool answers in one round trip and never blocks the turn. It asks
surface's gateway on :18700 to run `pronis-research ask`; that gateway already
owns the one-run-at-a-time slot and broadcasts the finished page to every
attached body as an `a2ui.panel`, so nothing here re-implements either. Before
paying for a web run it asks `verdict.decide`: a question the installed skill
library already covers answers `can` and stops.

`research` looks on the web, in our code and in our documents, one place at a
time; the engine's model picks which. The owner's private vault is a second
tool, `research_private`, so that each call is its own approval: it is
`requires_confirmation`, and the engine's approval policy keeps it in its
always-ask set, which neither the trust dial nor a remembered rule answers.
It reaches surface with the engine's own `gateway` token, because the
gateway refuses a vault run from any other principal but the cockpit's: the
research lane's token reads untrusted web pages and must never start one.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.security import taint, talk_scope
from openjarvis.security.taint import TaintLabel
from openjarvis.tools._stubs import BaseTool, ToolSpec

from . import local, vault
from .name import NAME
from .pronis_env import env
from .skills import Library, LibraryError, tokens
from .verdict import Decision, Task, Verdict, audit_line, decide
from .wiki import Wiki

#: The engine's "search by role, not name" sentence; empty on an engine from before
#: it (2026-12-09), so the tool still loads while the two repos update a pass apart.
QUERY_PRIVACY = getattr(taint, "QUERY_PRIVACY", "")

logger = logging.getLogger(__name__)

# Nothing here may import `.cli` or `.synth`, and that is the load-bearing
# constraint of this module rather than a style preference. This file is
# imported by the *engine's* venv, which has openjarvis and nothing of this
# lane's — the first thing down that chain is `.fetch`, which needs trafilatura.
# An ImportError here is not loud: `load_plugins` logs it and carries on, so the
# tool would simply never appear and no turn would ever know why. The run itself
# happens in surface's process, which does have the whole library; what
# crosses to this side is a question, a token and a socket. The three values
# below are therefore restated rather than imported, and
# `test_plugin.py::test_the_engine_side_constants_match_the_lane_they_mirror`
# is what keeps them honest.
#: `cli.MAX_QUESTION_CHARS`.
MAX_QUESTION_CHARS = 500
#: A question that is only a link: the run would answer what the page is, not what was asked.
BARE_LINK = re.compile(r"(?:\S*://|www\.)\S+")
BARE_LINK_REPLY = (
    "Nothing started: the question was only a link. Call research again with the person's"
    " whole question in their words, the link inside it."
)
#: `synth.DEFAULT_MAX_SOURCES` and `synth.MAX_SOURCES`.
DEFAULT_SOURCES = 3
MAX_SOURCES = 12
#: `synth.PLACES`: what `research` may search, and the place only
#: `research_private` searches.
OPEN_PLACES = ("web", "code", "docs")
#: `synth.SELECTIONS`' names: how a run picks its places and stops reading one.
SELECTIONS = ("fixed", "evidence")
#: `synth.SELECTION_ENV` and `synth.DEFAULT_SELECTION`.
SELECTION_ENV = "PRONIS_RESEARCH_SELECTION"
DEFAULT_SELECTION = "evidence"
#: `synth.DEPTHS`: one pass per place, or the web read once per angle of the question.
DEPTHS = ("normal", "extended")
VAULT = "vault"
#: `cli.DEFAULT_WIKI`, resolved from this file rather than from cli.py's
#: REPO_ROOT — both sit one directory apart inside the same package.
DEFAULT_WIKI = Path(__file__).resolve().parents[2] / "var" / "review" / "wiki"
#: `synth.token_path`'s pair: this lane's own principal, and the pre-migration
#: shared file behind it.
TOKEN_DIR = "~/.config/pronis/tokens"
TOKEN_LEGACY = "~/.config/pronis/token"
PRINCIPAL = "research"
#: The engine's own principal, the only one besides the cockpit's that
#: surface lets start a vault run.
VAULT_PRINCIPAL = "gateway"

#: surface's gateway (Spec 1), the only process that both runs the CLI and
#: can reach the open surfaces.
DEFAULT_SURFACE = "ws://127.0.0.1:18700"
#: Where `seed/install.sh` puts the library the verdict reads.
DEFAULT_SKILLS = Path("~/.agents/skills")
#: One JSON line per verdict, beside the wiki the run writes into.
DEFAULT_AUDIT = DEFAULT_WIKI.parent / "verdicts.jsonl"
#: Long enough for the gateway's opening snapshot, short enough to stay inside
#: a turn: the run itself happens after this call returns.
HANDSHAKE_S = 15.0

#: A run for someone else (a trusted `@jarvis` caller, a room bot) waits for its findings:
#: pronis-research's own CLI, `ask --no-save --no-critic --where web`, the lent run context's
#: guest door uses (D.107). Web only, nothing written, no critic (a cloud model); pronis D.161.
LENT_CLI_ENV = "PRONIS_RESEARCH_CLI"
DEFAULT_LENT_CLI = Path(__file__).resolve().parents[2] / ".venv" / "bin" / "pronis-research"
#: A page took about two minutes on the owner's local models (2 pages, 4 min 20 s, 2026-11-25):
#: 3 pages fit a normal run's 600 s; extended reads up to four angles of 3 pages each.
LENT_TIMEOUT_S = {"normal": 600.0, "extended": 1800.0}
LENT_SOURCES = DEFAULT_SOURCES
LENT_MAX_CLAIMS = 20
#: Ends a finding in a lent answer that only weak-rated sources back (the weak setting names them).
LENT_WEAK = " (Limited support in the sources checked: an opinion)"
#: Cleared for a lent run: no step escalates to a cloud model whatever the owner's lane uses.
#: `PRONIS_RESEARCH_MODEL` too: the new name is read first, so it would outvote the lent model.
LENT_DROPPED_ENV = (
    "HAI_RESEARCH_ESCALATE", "PRONIS_RESEARCH_ESCALATE",
    "HAI_RESEARCH_MODEL", "PRONIS_RESEARCH_MODEL",
)
#: The app that runs research on its own (no box behind it) sets this: every run is the
#: lent shape, against the endpoint `synth.API_KEY_ENV` names. Restated from `synth`, see above.
STANDALONE_ENV = "PRONIS_RESEARCH_STANDALONE"
API_KEY_ENV = "PRONIS_RESEARCH_API_KEY"
PROGRESS_ENV = "PRONIS_RESEARCH_PROGRESS"
#: `synth.PROGRESS_PREFIX`.
PROGRESS_PREFIX = "progress: "
#: context's "a local model on one of the owner's own boxes", the model the asker's own
#: answer runs on (texting `jarvis_turn.LOCAL_MODEL`); `local` is only this box's.
LENT_MODEL = "any-local"
LENT_BUSY = "Another research is running for someone right now; answer without it."
#: Said after every failed run: "try again later" alone made an agent start a second run.
LENT_REPORT = "Tell the person the research failed; do not run it again unless they ask."
_lent_lock = threading.Lock()


def lent_argv(question: str, depth: str) -> list[str]:
    base = shlex.split(env(LENT_CLI_ENV) or "")
    if not base and os.environ.get(STANDALONE_ENV):
        # The app on its own has no `.venv/bin/pronis-research`: the engine's own interpreter
        # runs the bundled package (on its PYTHONPATH).
        base = [sys.executable, "-m", "research.cli"]
    base = base or [str(DEFAULT_LENT_CLI)]
    # `--` so a question that starts with a dash is still the question.
    return [*base, "ask", "--no-save", "--no-critic", "--where", "web", "--depth", depth,
            "--max-sources", str(LENT_SOURCES), "--", question]


def _no_window() -> dict[str, Any]:
    """Popen/run kwargs: on Windows the child gets no console window, as the app's engine
    has none (a flashing terminal per research run otherwise)."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def run_lent(
    argv: list[str], timeout: float, on_progress: Callable[[str], None] | None = None
) -> str:
    """The CLI's stdout; it prints one JSON object, `{"error": ...}` on failure. A run past
    ``timeout`` is killed and raises ``subprocess.TimeoutExpired``, with or without a listener.

    ``on_progress`` gets each step the CLI prints on stderr as it happens."""
    # A run on the person's own endpoint keeps the model they picked; context's `any-local`
    # means nothing to it.
    own_endpoint = bool(os.environ.get(API_KEY_ENV))
    child = {
        k: v for k, v in os.environ.items()
        if k not in LENT_DROPPED_ENV or (own_endpoint and k == "PRONIS_RESEARCH_MODEL")
    }
    if not own_endpoint:
        child["PRONIS_RESEARCH_MODEL"] = LENT_MODEL
    if on_progress is None:
        done = subprocess.run(
            argv, capture_output=True, text=True, timeout=timeout, env=child, check=False,
            **_no_window(),
        )
        return done.stdout
    child[PROGRESS_ENV] = "1"
    proc = subprocess.Popen(  # noqa: S603
        argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=child,
        **_no_window(),
    )
    timed_out = threading.Event()

    def _kill() -> None:
        timed_out.set()
        proc.kill()

    timer = threading.Timer(timeout, _kill)
    timer.start()
    try:
        # The digest can pass a pipe's buffer (64 KiB on Linux, a few KB on Windows): stdout
        # drains in its own thread while stderr is read, or the child blocks on a full pipe.
        out_parts: list[str] = []
        drain = threading.Thread(target=lambda: out_parts.append(proc.stdout.read()), daemon=True)
        drain.start()
        for line in proc.stderr:
            if line.startswith(PROGRESS_PREFIX):
                try:
                    on_progress(line.removeprefix(PROGRESS_PREFIX).strip())
                except Exception:  # noqa: BLE001 -- a listener's failure must not end the run
                    logger.warning("a research step listener failed", exc_info=True)
        drain.join()
        out = "".join(out_parts)
        proc.wait()
    finally:
        timer.cancel()
        proc.kill()
        proc.stdout.close()
        proc.stderr.close()
    if timed_out.is_set():
        # As without a listener: the caller says "did not finish", never a cut-off result.
        raise subprocess.TimeoutExpired(argv, timeout)
    return out


def lent_answer(result: dict[str, Any]) -> str:
    """The digest, the findings citing their pages by number, then each page once.

    The same text as context's `guest_research.answer`, which carries the same ``weak`` suffix
    (its test pins the same literal as ``test_the_lent_answer_marks_a_weak_finding`` here):
    a finding only weak-rated sources back ends with ``LENT_WEAK``, because the digest
    calls those opinions and the list must not number them as plain findings. A research
    without the `weak` key gives the unmarked text.
    """
    lines = [str(result.get("digest") or "").strip()]
    claims = [c for c in result.get("claims") or [] if isinstance(c, dict) and c.get("text")]
    # Each page is listed once and cited by number: a URL and a quote under every finding made
    # the answer twice as long and said each thing twice (friend's report, 2026-12-24).
    cited: dict[str, int] = {}
    if claims:
        lines += ["", "Findings:"]
        for n, claim in enumerate(claims[:LENT_MAX_CLAIMS], 1):
            url = claim.get("url")
            mark = f" [{cited.setdefault(url, len(cited) + 1)}]" if url else ""
            weak = LENT_WEAK if claim.get("weak") else ""
            lines.append(f"{n}. {claim['text']}{mark}{weak}")
    if cited:
        lines += ["", "Sources:", *(f"[{n}] {url}" for url, n in cited.items())]
    footer = [f"Pages read: {len(result.get('sources') or [])}."]
    angles = [a for a in result.get("angles") or [] if isinstance(a, str)]
    if len(angles) > 1:
        footer.append(f"Angles searched: {len(angles)}.")
    tokens = result.get("tokens")
    if isinstance(tokens, dict) and isinstance(tokens.get("total"), int) and tokens["total"] > 0:
        footer.append(f"Model tokens used: {tokens['total']:,}.")
    lines += ["", " ".join(footer)]
    return "\n".join(lines).strip()


class ResearchToolError(RuntimeError):
    """The run could not be started. Never raised for a run that failed later."""


def token_path(principal: str = PRINCIPAL) -> Path:
    """A principal's token file, or the shared one on a box predating the split."""
    own = Path(TOKEN_DIR).expanduser() / principal
    return own if own.is_file() else Path(TOKEN_LEGACY).expanduser()


def read_token(principal: str = PRINCIPAL) -> str:
    return token_path(principal).read_text().strip()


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
    where: tuple[str, ...] | None = OPEN_PLACES,
    selection: str | None = None,
    depth: str | None = None,
    *,
    url: str = DEFAULT_SURFACE,
    timeout: float = HANDSHAKE_S,
) -> str:
    """Hand the question to surface and return once it says the run started."""
    from websockets.sync.client import connect  # openjarvis's own dependency

    try:
        token = read_token(VAULT_PRINCIPAL if VAULT in (where or ()) else PRINCIPAL)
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
            message = {
                "type": "research.run",
                "question": question,
                "sources": sources,
            }
            if where is not None:  # none named: the run's selection picks the places
                message["where"] = list(where)
            if selection:
                message["selection"] = selection
            if depth:
                message["depth"] = depth
            socket.send(json.dumps(message))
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
        raise ResearchToolError(f"surface at {url} did not take the run: {exc}") from exc


def _owner_tool(name: str):
    """Register a tool of the owner's own box: the private-vault ones. The app on its own
    (`PRONIS_RESEARCH_STANDALONE`) has no vault, so they never register there; read when the
    plugin is imported, which the engine does at launch, after the app set its environment."""
    if os.environ.get(STANDALONE_ENV):
        return lambda cls: cls
    return ToolRegistry.register(name)


@ToolRegistry.register("research")
class ResearchTool(BaseTool):
    """Research a question on the web, our code or our documents, in the background."""

    tool_id = "research"
    group = "Web"

    def __init__(
        self,
        *,
        start: Callable[..., str] = start_run,
        skills_root: Path = DEFAULT_SKILLS,
        wiki_root: Path = DEFAULT_WIKI,
        audit: Path = DEFAULT_AUDIT,
        allowed_tools: frozenset[str] = frozenset(),
        lent: Callable[[list[str], float], str] = run_lent,
    ) -> None:
        self._lent = lent
        self._start = start
        self._skills_root = skills_root
        self._wiki_root = wiki_root
        self._audit = audit
        self._allowed_tools = allowed_tools

    def _for_someone_else(self) -> bool:
        return bool(talk_scope.asker()) or bool(os.environ.get(STANDALONE_ENV))

    #: The engine hands `execute` an `on_progress` for the steps of a lent run.
    streams_progress = True

    @property
    def is_local(self) -> bool:  # type: ignore[override]
        # A lent run's findings are web pages: the engine stamps them EXTERNAL.
        return not self._for_someone_else()

    @property
    def spec(self) -> ToolSpec:
        if self._for_someone_else():
            return ToolSpec(
                name="research",
                description=(
                    "Research a question on the web and get cited findings back: it searches,"
                    " reads several pages and keeps only what a page actually says. Use it when"
                    " a quick web_search is not enough to answer well. Takes one to several"
                    " minutes. depth 'extended' splits the question into angles and reads more"
                    " pages; use it only for broad questions. " + QUERY_PRIVACY
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "question": {"type": "string", "description": (
                            f"The question to research, up to {MAX_QUESTION_CHARS} characters.")},
                        "depth": {"type": "string", "enum": list(DEPTHS), "description": (
                            "How wide the web is read (default normal).")},
                    },
                    "required": ["question"],
                },
                category="memory",
                timeout_seconds=LENT_TIMEOUT_S["extended"] + 60,
            )
        return ToolSpec(
            name="research",
            description=(
                "Research a question and write a cited wiki page. It looks in each"
                " place in `where`, one at a time, then presents the findings together."
                " Returns immediately: the run takes minutes and its page appears"
                " on the open surfaces when it is done. For the owner's private notes"
                " use research_private instead. " + QUERY_PRIVACY
            ),
            parameters={
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": (
                            f"The question to research, up to {MAX_QUESTION_CHARS} characters:"
                            " the person's whole question in their words, with any link they"
                            " gave inside it, never a link alone."
                        ),
                    },
                    "sources": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_SOURCES,
                        "description": (
                            f"How many sources to read in each place, 1-{MAX_SOURCES}"
                            f" (default {DEFAULT_SOURCES}). Each adds about a minute; ask"
                            " for more when the question is broad or the sources may disagree."
                        ),
                    },
                    "where": {
                        "type": "array",
                        "items": {"type": "string", "enum": list(OPEN_PLACES)},
                        "minItems": 1,
                        "uniqueItems": True,
                        "description": (
                            "Where to look (default all three). web: the internet, for"
                            f" anything outside {NAME}. code: the {NAME} repositories, for"
                            " how something here works or where it lives. docs: our own"
                            " documents and the memoryfield, for what was decided, measured"
                            " or written down. Each place costs `sources` more minutes."
                        ),
                    },
                    "selection": {
                        "type": "string",
                        "enum": list(SELECTIONS),
                        "description": (
                            "How places and sources are chosen (default evidence). evidence:"
                            " reads only the places the question matches and stops a place"
                            " after two sources with nothing new. fixed: every place in"
                            " `where`, all `sources` sources each."
                        ),
                    },
                    "depth": {
                        "type": "string",
                        "enum": list(DEPTHS),
                        "description": (
                            "How wide the web is read (default normal). extended: splits the"
                            " question into angles and reads the web once per angle, several"
                            " times slower. Use it for broad questions or when the user asks"
                            " for deep or thorough research."
                        ),
                    },
                },
                "required": ["question"],
            },
            category="memory",
        )

    def execute(self, **params: Any) -> ToolResult:
        on_progress = params.pop("on_progress", None)
        question = str(params.get("question") or "").strip()
        if not question:
            return self._fail("no question given")
        if BARE_LINK.fullmatch(question):
            return self._fail(BARE_LINK_REPLY)
        if len(question) > MAX_QUESTION_CHARS:
            return self._fail(f"question is over {MAX_QUESTION_CHARS} characters")
        if self._for_someone_else():
            return self._lent_run(question, str(params.get("depth") or "normal"), on_progress)
        raw_sources = params.get("sources")
        try:
            # A model often sends "5" for 5; a bool is an int to Python, never a count.
            sources = DEFAULT_SOURCES if raw_sources is None else int(raw_sources)
        except (TypeError, ValueError):
            sources = 0
        if isinstance(raw_sources, bool) or not 1 <= sources <= MAX_SOURCES:
            return self._fail(f"sources must be a whole number from 1 to {MAX_SOURCES}")
        selection = params.get("selection") or env(SELECTION_ENV) or DEFAULT_SELECTION
        if selection not in SELECTIONS:
            return self._fail(f"selection must be one of {', '.join(SELECTIONS)}")
        depth = params.get("depth")
        if depth is not None and depth not in DEPTHS:
            return self._fail(f"depth must be one of {', '.join(DEPTHS)}")
        raw_where = params.get("where")
        where: tuple[str, ...] | None
        if raw_where is None:
            # fixed reads every open place, as before; evidence picks among them itself.
            where = OPEN_PLACES if selection == "fixed" else None
        elif isinstance(raw_where, str):  # a model often sends "code" for ["code"]
            where = (raw_where,)
        elif isinstance(raw_where, list):
            where = tuple(dict.fromkeys(str(place) for place in raw_where))
        else:
            where = ()
        if where is not None and (not where or any(p not in OPEN_PLACES for p in where)):
            return self._fail(f"where must list places among {', '.join(OPEN_PLACES)}")
        # The skill verdict weighs a web run's cost; a local-only run never pays it.
        if where is not None and "web" not in where:
            return self._started(question, sources, where, "no web run", selection, depth)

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
        verdict = decision.verdict.value if decision is not None else "no library"
        return self._started(question, sources, where, f"verdict: {verdict}", selection, depth)

    def _started(
        self, question: str, sources: int, where: tuple[str, ...] | None, note: str,
        selection: str | None = None, depth: str | None = None,
    ) -> ToolResult:
        try:
            # Keyword only when asked, so a transport written before it still fits.
            extra = {k: v for k, v in (("selection", selection), ("depth", depth)) if v}
            self._start(question, sources, where, **extra)
        except ResearchToolError as exc:
            return self._fail(str(exc))
        # The run has only started, so these words are the whole reply: the engine
        # ends the turn on them (`ends_turn`) rather than letting the model narrate
        # findings that do not exist yet.
        return ToolResult(
            tool_name=self.tool_id,
            content=(
                f"Researching {question!r} in"
                f" {', '.join(where) if where else 'the places it matches'},"
                f" up to {sources} sources each"
                f" ({note}). It takes a few minutes; the answer then arrives in this talk"
                " and its page on the research page."
            ),
            success=True,
            metadata={"ends_turn": True},
        )

    def _lent_run(
        self, question: str, depth: str, on_progress: Callable[[str], None] | None = None
    ) -> ToolResult:
        if depth not in DEPTHS:
            return self._fail(f"depth must be one of {', '.join(DEPTHS)}")
        # One at a time: a run is minutes of the local model; a second would only queue.
        if not _lent_lock.acquire(blocking=False):
            return self._fail(LENT_BUSY)
        try:
            # Keyword only when asked, so a transport written before it still fits.
            extra = {"on_progress": on_progress} if on_progress else {}
            raw = self._lent(lent_argv(question, depth), LENT_TIMEOUT_S[depth], **extra)
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning("lent research did not run: %s", type(exc).__name__)
            return self._fail(f"The research did not finish. {LENT_REPORT}")
        finally:
            _lent_lock.release()
        try:
            result = json.loads(raw.strip().splitlines()[-1]) if raw.strip() else {}
        except ValueError:
            result = {}
        # Never the CLI's own error text: it can name a path or this box's addresses.
        if not isinstance(result, dict) or result.get("error") or not result.get("digest"):
            return self._fail(f"The research found nothing it could cite. {LENT_REPORT}")
        return ToolResult(tool_name=self.tool_id, content=lent_answer(result), success=True)

    def _fail(self, message: str) -> ToolResult:
        return ToolResult(tool_name=self.tool_id, content=message, success=False)


@_owner_tool("research_private")
class PrivateResearchTool(ResearchTool):
    """Search the owner's private vault, only after the owner approves this call."""

    tool_id = "research_private"
    group = "Notes and memory"
    streams_progress = False

    def _for_someone_else(self) -> bool:
        return False

    @property
    def spec(self) -> ToolSpec:
        spec = super().spec
        properties = {
            k: v for k, v in spec.parameters["properties"].items()
            if k not in ("where", "selection", "depth")
        }
        return ToolSpec(
            name=self.tool_id,
            description=(
                "Search the owner's private notes (their personal vault) and write a cited"
                " page that stays on this machine. Use it only when the answer is in their"
                " own notes and vault_find's names did not lead to it. Call it directly,"
                " without asking first: calling it shows the"
                " owner an approval card, and nothing is read until they approve it."
            ),
            parameters={**spec.parameters, "properties": properties},
            category=spec.category,
            requires_confirmation=True,
        )

    def execute(self, **params: Any) -> ToolResult:
        question = str(params.get("question") or "").strip()
        if not question:
            return self._fail("no question given")
        if len(question) > MAX_QUESTION_CHARS:
            return self._fail(f"question is over {MAX_QUESTION_CHARS} characters")
        raw_sources = params.get("sources")
        try:
            sources = DEFAULT_SOURCES if raw_sources is None else int(raw_sources)
        except (TypeError, ValueError):
            sources = 0
        if isinstance(raw_sources, bool) or not 1 <= sources <= MAX_SOURCES:
            return self._fail(f"sources must be a whole number from 1 to {MAX_SOURCES}")
        return self._started(question, sources, (VAULT,), "approved by the owner")


def _number(params: dict, key: str, default: int) -> int | None:
    raw = params.get(key, default)
    if raw is None:
        return default
    if isinstance(raw, bool):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


_VAULT_PARAM = {
    "type": "string",
    "description": f"Which vault, by the name listed above (default {local.PRIVATE!r}).",
}


def _listed(roots: dict[str, Path] | None) -> dict[str, Path]:
    return roots if roots is not None else local.vaults()


def _vaults_line(roots: dict[str, Path] | None) -> str:
    """The owner's vaults, named in the description only when there is more than one."""
    try:
        names = list(_listed(roots))
    except (OSError, ValueError) as exc:
        return f" (The owner's list of vaults cannot be read: {exc}.)"
    if len(names) < 2:
        return ""
    return (f" The owner's vaults: {', '.join(names)}; name one with `vault`"
            f" ({local.PRIVATE!r} when left out). Every one is as private as the first.")


def _pick_vault(roots: dict[str, Path] | None, params: dict) -> tuple[Path, str]:
    """The named vault's folder, or a refusal saying which names exist."""
    try:
        listed = _listed(roots)
    except (OSError, ValueError) as exc:
        return Path(), f"The owner's list of vaults cannot be read: {exc}"
    pinned = talk_scope.vaults()
    name = str(params.get("vault") or (pinned[0] if pinned else local.PRIVATE))
    if pinned and name not in pinned:
        # Code, not the prompt, keeps a pinned agent (a room bot) out of other vaults.
        return Path(), f"This assistant may only look in: {', '.join(pinned)}."
    if name not in listed:
        return Path(), f"No vault named {name!r}. The owner's vaults: {', '.join(listed)}."
    root = listed[name]
    if name != local.PRIVATE and not root.is_dir():
        return Path(), f"The {name} vault is not on this box: nothing can be looked up in it."
    return root, ""


@_owner_tool("vault_find")
class VaultFindTool(BaseTool):
    """Note names in the owner's vaults; of their text, only the map and folder descriptions."""

    tool_id = "vault_find"
    group = "Notes and memory"

    def __init__(self, root: Path | None = None, *, vaults: dict[str, Path] | None = None) -> None:
        self._roots = vaults or ({local.PRIVATE: root} if root else None)

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "Find notes in the owner's private vault (their own notes: journal, work,"
                " projects, plans, people) by name. Called with no words, it returns the"
                " vault's map and its folders, each with the folders inside it and the one-line"
                " description its own folder note gives: start there to learn where things"
                " live. With words, it lists matching note names and when each last changed;"
                " with inside=true, the notes whose text holds the words. Beyond the map and"
                " those descriptions it never shows a note's text: open one with vault_read."
                + _vaults_line(self._roots)
            ),
            parameters={
                "type": "object",
                "properties": {
                    "vault": _VAULT_PARAM,
                    "query": {
                        "type": "string",
                        "description": (
                            "Words naming the subject, e.g. a project, person or month."
                            " Empty: the map."
                        ),
                    },
                    "folder": {
                        "type": "string",
                        "description": (
                            "Only look inside this folder of the vault, as the map names it."
                        ),
                    },
                    "inside": {
                        "type": "boolean",
                        "description": (
                            "Match the words in the notes' text instead of their names"
                            " (default false)."
                        ),
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": vault.LIST_MAX,
                        "description": f"How many names to list (default {vault.LIST_DEFAULT}).",
                    },
                },
            },
            category="memory",
        )

    def execute(self, **params: Any) -> ToolResult:
        limit = _number(params, "limit", vault.LIST_DEFAULT)
        if limit is None:
            return ToolResult(
                tool_name=self.tool_id, content="limit must be a whole number", success=False
            )
        root, refusal = _pick_vault(self._roots, params)
        if refusal:
            return ToolResult(tool_name=self.tool_id, content=refusal, success=False)
        text = vault.find(root, str(params.get("query") or ""), str(params.get("folder") or ""),
                          limit, params.get("inside") is True)
        return ToolResult(tool_name=self.tool_id, content=text, success=True)


@_owner_tool("vault_read")
class VaultReadTool(BaseTool):
    """One note of the owner's vaults, only after the owner approves this call."""

    tool_id = "vault_read"
    group = "Notes and memory"
    # A note is secret whatever it says: the talk that read one holds anything that would
    # send text off the box (research, web search) for the owner's approval.
    output_taint = frozenset({TaintLabel.SECRET})

    def __init__(self, root: Path | None = None, *, vaults: dict[str, Path] | None = None) -> None:
        self._roots = vaults or ({local.PRIVATE: root} if root else None)

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=self.tool_id,
            description=(
                "Read one note of the owner's private vault, by the path vault_find listed."
                " Call it directly, without asking first: calling it shows the owner an"
                " approval card, and nothing is read until they approve it. Long notes come"
                " in parts: the reply says which start to ask for next."
                + _vaults_line(self._roots)
            ),
            parameters={
                "type": "object",
                "properties": {
                    "vault": _VAULT_PARAM,
                    "path": {
                        "type": "string",
                        "description": (
                            "The note's path inside the vault, exactly as vault_find listed it."
                        ),
                    },
                    "start": {
                        "type": "integer",
                        "minimum": 0,
                        "description": (
                            "Character to start from (default 0), for the next part of a"
                            " long note."
                        ),
                    },
                    "max_chars": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": vault.READ_MAX,
                        "description": f"How much to read (default {vault.READ_CHARS}).",
                    },
                },
                "required": ["path"],
            },
            category="memory",
            requires_confirmation=True,
        )

    def skips_card(self, params: dict) -> bool:
        """No card for an agent pinned to vaults, reading one of them that the owner's
        vaults.toml lists as `cardless`; never the private vault. The pin alone grants
        nothing: any engine token holder can create a pinned agent."""
        pinned = talk_scope.vaults()
        if not pinned:
            return False
        name = str(params.get("vault") or pinned[0])
        try:
            cardless = local.cardless()
        except (OSError, ValueError):
            return False
        return name in pinned and name in cardless and name != local.PRIVATE

    def execute(self, **params: Any) -> ToolResult:
        start = _number(params, "start", 0)
        size = _number(params, "max_chars", vault.READ_CHARS)
        if start is None or size is None:
            return ToolResult(
                tool_name=self.tool_id, content="start and max_chars must be whole numbers",
                success=False,
            )
        root, refusal = _pick_vault(self._roots, params)
        if refusal:
            return ToolResult(tool_name=self.tool_id, content=refusal, success=False)
        ok, text = vault.read(root, str(params.get("path") or ""), start, size)
        return ToolResult(tool_name=self.tool_id, content=text, success=ok)


__all__ = [
    "PrivateResearchTool",
    "VaultFindTool",
    "VaultReadTool",
    "ResearchTool",
    "ResearchToolError",
    "capability",
    "start_run",
]
