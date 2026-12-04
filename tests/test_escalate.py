"""HAI_RESEARCH_ESCALATE: an opt-in cloud model for a whole web-only run.

The proxy seam (`synth.proxy_chat`) is replaced by a recorder; no model, proxy or live web.
"""

from __future__ import annotations

import json

import pytest

from pronis_research import cli, synth
from pronis_research.polite import RateLimiter
from pronis_research.synth import ANGLES_PROMPT, PRESENT_PROMPT, SynthError, research
from pronis_research.wiki import Wiki
from tests.test_depth import ANGLE_1, ANGLE_2, QUESTION, WebHandler, searcher

HITS = {QUESTION: ["a", "b"], ANGLE_1: ["a"], ANGLE_2: ["c"]}


class Recorder:
    """Stands in for `proxy_chat`: answers like `test_depth.Model`, noting escalations."""

    def __init__(self, model):
        self.model = model
        self.calls: list[tuple[str | None, str]] = []

    def __call__(self, messages, *, escalate=None, escalate_reason=""):
        self.calls.append((escalate, escalate_reason))
        return self.model(messages)


@pytest.fixture
def recorder(monkeypatch):
    from tests.test_depth import Model

    rec = Recorder(Model())
    monkeypatch.setattr(synth, "proxy_chat", rec)
    return rec


def run(base, rec, **kw):
    return research(
        QUESTION, chat=rec, max_sources=2, where=kw.pop("where", ["web"]),
        search_kwargs={"search_fn": searcher(base, HITS, []), "limiter": RateLimiter(0)},
        limiter=RateLimiter(0), **kw,
    )


def test_unset_escalates_nothing(make_server, recorder, monkeypatch):
    monkeypatch.delenv(synth.ESCALATE_ENV, raising=False)
    with make_server(WebHandler) as base:
        run(base, recorder)
    assert len(recorder.calls) == 3 and {c[0] for c in recorder.calls} == {None}


def test_empty_counts_as_unset(make_server, recorder, monkeypatch):
    monkeypatch.setenv(synth.ESCALATE_ENV, " ")
    with make_server(WebHandler) as base:
        run(base, recorder)
    assert {c[0] for c in recorder.calls} == {None}


@pytest.mark.parametrize("purpose", synth.ESCALATABLE)
def test_a_purpose_escalates_every_call_of_the_run(make_server, recorder, monkeypatch, purpose):
    monkeypatch.setenv(synth.ESCALATE_ENV, purpose)
    with make_server(WebHandler) as base:
        run(base, recorder, depth="extended")
    assert recorder.calls
    assert {c[0] for c in recorder.calls} == {purpose}
    assert {c[1] for c in recorder.calls} == {
        "research angle split", "research synthesis", "research present"}


def test_a_value_outside_the_allowed_purposes_is_an_error(make_server, recorder, monkeypatch):
    monkeypatch.setenv(synth.ESCALATE_ENV, "wrap")
    with make_server(WebHandler) as base, pytest.raises(SynthError, match="reason, cheap"):
        run(base, recorder)
    assert recorder.calls == []


@pytest.mark.parametrize("place", ["code", "docs", "vault"])
def test_a_local_place_is_refused_before_any_call(tmp_path, recorder, monkeypatch, place):
    monkeypatch.setenv(synth.ESCALATE_ENV, "reason")
    with pytest.raises(SynthError, match="only the web"):
        research(QUESTION, wiki=Wiki(tmp_path), where=["web", place], chat=recorder)
    assert recorder.calls == []


def test_the_cli_reports_the_refusal_as_an_error_object(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(synth.ESCALATE_ENV, "reason")
    argv = ["ask", "--wiki", str(tmp_path), "--no-save", "--where", "vault", "--", QUESTION]
    code = cli.main(argv)
    out = capsys.readouterr().out
    assert code == 1 and "only the web" in json.loads(out)["error"]


def test_the_prompts_are_unchanged_by_the_switch():
    assert ANGLES_PROMPT and PRESENT_PROMPT
