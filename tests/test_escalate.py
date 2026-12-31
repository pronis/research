"""PRONIS_RESEARCH_ESCALATE: an opt-in cloud model for a whole web-only run.

The proxy seam (`synth.proxy_chat`) is replaced by a recorder; no model, proxy or live web.
"""

from __future__ import annotations

import json

import pytest

from research import cli, synth
from research.polite import RateLimiter
from research.synth import ANGLES_PROMPT, PRESENT_PROMPT, SynthError, research
from research.wiki import Page, Wiki
from tests.test_depth import ANGLE_1, ANGLE_2, QUESTION, WebHandler, searcher

HITS = {QUESTION: ["a", "b"], ANGLE_1: ["a"], ANGLE_2: ["c"]}

#: Spelled out, so these tests fail on behaviour in a version that lacks the setting.
CRITIC_ENV = "PRONIS_RESEARCH_CRITIC_ESCALATE"


class Recorder:
    """Stands in for `proxy_chat`: answers like `test_depth.Model`, noting escalations."""

    def __init__(self, model):
        self.model = model
        self.calls: list[tuple[str | None, str]] = []

    def __call__(self, messages, *, escalate=None, escalate_reason=""):
        self.calls.append((escalate, escalate_reason))
        if messages[0]["content"] == synth.CRITIC_PROMPT:
            return json.dumps({"ranked": [{"n": 1, "why": "docs"}, {"n": 2, "why": "blog"}]})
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


# --- the ranking of search results runs on the run's own model -


@pytest.mark.parametrize("purpose", [None, *synth.ESCALATABLE])
def test_the_ranking_uses_the_model_the_rest_of_the_run_uses(
    make_server, recorder, monkeypatch, purpose
):
    monkeypatch.setenv(synth.ESCALATE_ENV, purpose or "")
    monkeypatch.delenv(CRITIC_ENV, raising=False)
    with make_server(WebHandler) as base:
        run(base, recorder, critic=True)
    assert len(recorder.calls) == 4  # the ranking, two pages, the presenter
    assert {c[0] for c in recorder.calls} == {purpose}
    if purpose:
        assert recorder.calls[0][1] == synth.CRITIC_REASON  # named in the ledger


def test_a_caller_can_name_a_cloud_model_for_the_ranking_alone(make_server, recorder, monkeypatch):
    monkeypatch.delenv(synth.ESCALATE_ENV, raising=False)
    monkeypatch.setenv(CRITIC_ENV, "cheap")
    with make_server(WebHandler) as base:
        run(base, recorder, critic=True)
    assert [c[0] for c in recorder.calls] == ["cheap", None, None, None]


@pytest.mark.parametrize("name,value,expected", [
    (synth.ESCALATE_ENV, "cheap", "cheap"),
    (synth.MODEL_ENV, "box/desk/some-model", None),
])
def test_a_picked_model_wins_over_the_ranking_setting(
    make_server, recorder, monkeypatch, name, value, expected
):
    monkeypatch.delenv(synth.ESCALATE_ENV, raising=False)
    monkeypatch.setenv(CRITIC_ENV, "reason")
    monkeypatch.setenv(name, value)
    with make_server(WebHandler) as base:
        run(base, recorder, critic=True)
    assert len(recorder.calls) == 4 and {c[0] for c in recorder.calls} == {expected}


def test_a_run_over_the_private_notes_never_ranks_in_the_cloud(
    make_server, recorder, monkeypatch, tmp_path
):
    monkeypatch.delenv(synth.ESCALATE_ENV, raising=False)
    monkeypatch.setenv(CRITIC_ENV, "reason")
    with make_server(WebHandler) as base:
        run(base, recorder, critic=True, where=["web", "vault"], local_roots={"vault": tmp_path})
    assert recorder.calls and {c[0] for c in recorder.calls} == {None}


def test_a_bad_ranking_setting_does_not_stop_a_run_that_ranks_nothing(
    make_server, recorder, monkeypatch
):
    monkeypatch.delenv(synth.ESCALATE_ENV, raising=False)
    monkeypatch.setenv(CRITIC_ENV, "wrap")
    with make_server(WebHandler) as base:
        run(base, recorder)
    assert recorder.calls


def test_a_ranking_purpose_outside_the_allowed_ones_is_an_error(recorder, monkeypatch):
    monkeypatch.delenv(synth.ESCALATE_ENV, raising=False)
    monkeypatch.setenv(CRITIC_ENV, "wrap")
    with pytest.raises(SynthError, match=CRITIC_ENV):
        research(QUESTION, chat=recorder, where=["web"], critic=True)
    assert recorder.calls == []


@pytest.mark.parametrize("name,value,shown", [
    (None, None, True),
    (synth.MODEL_ENV, "box/desk/some-model", True),  # the owner's own box
    (synth.ESCALATE_ENV, "cheap", False),
    (synth.MODEL_ENV, "shared/friend/some-model", False),
    (synth.MODEL_ENV, "any-shared", False),
    (synth.API_KEY_ENV, "sk-somewhere", False),
    (synth.HEADERS_ENV, '{"x-login": "guest"}', False),
])
def test_the_names_of_your_other_pages_stay_on_your_own_computers(
    make_server, recorder, monkeypatch, tmp_path, name, value, shown
):
    # A page is named after its question, private runs included, so a name says what was asked.
    for each in (synth.MODEL_ENV, synth.ESCALATE_ENV, synth.API_KEY_ENV, synth.HEADERS_ENV):
        monkeypatch.delenv(each, raising=False)
    if name:
        monkeypatch.setenv(name, value)
    wiki = Wiki(tmp_path / "review")
    wiki.save(Page(slug="my-private-question", title="Mine", links=["topic"]))
    prompts: list[str] = []
    answer = recorder.model
    recorder.model = lambda messages: (prompts.append(str(messages)), answer(messages))[1]
    with make_server(WebHandler) as base:
        run(base, recorder, wiki=wiki)
    assert any("WIKI PAGES: " in p for p in prompts)
    assert any("my-private-question" in p for p in prompts) is shown
