"""Which places a run reads and when it stops reading one: the `fixed` and `evidence` selections.

The local readers and the BM25 scorer are replaced at the seams `research()` calls
(`synth.read_local`, `synth.best_local_score`); the model is a fake that cites the
first source each step shows, and says something new only for the sources in `NEW`.
"""

from __future__ import annotations

import json
import re

import pytest

from research import synth
from research.fetch import FetchedPage
from research.synth import (
    PRESENT_PROMPT,
    PRESENT_PROMPT_ONE_PLACE,
    SELECTIONS,
    SYSTEM_PROMPT,
    Selection,
    SynthError,
    research,
)
from research.wiki import Wiki

PRESENTERS = (PRESENT_PROMPT, PRESENT_PROMPT_ONE_PLACE)
QUESTION = "how does the guest door check identity"


def pages(place, n):
    return [
        FetchedPage(url=f"file:///{place}/{i}.md", text=f"{place} source {i} text here",
                    fetched_at="2026-10-31")
        for i in range(1, n + 1)
    ]


class Model:
    """Step k (1-based, per place) restates one claim; it is new only when `k in new`."""

    def __init__(self, new=(1,)):
        self.calls = []
        self.new = set(new)

    def __call__(self, messages):
        self.calls.append(messages)
        if messages[0]["content"] in PRESENTERS:
            return json.dumps({"digest": "Presented.", "order": []})
        return self.reply(messages[-1]["content"])

    def reply(self, shown):
        place = re.findall(r"file:///(\w+)/", shown)[-1]
        n = int(re.findall(r"SOURCE (\d+) file:", shown)[-1])
        text = f"{place} claim {n}" if n in self.new else f"{place} claim 1"
        quote = f"{place} source {n} text"
        return json.dumps({"digest": "d", "claims": [{"text": text, "source": n, "quote": quote}]})

    def steps(self):
        return [m for m in self.calls if m[0]["content"] == SYSTEM_PROMPT]


@pytest.fixture(autouse=True)
def readers(monkeypatch):
    monkeypatch.setattr(
        synth, "read_local", lambda place, q, *, max_sources, roots=None: pages(place, max_sources)
    )


def test_fixed_reads_every_place_to_the_ceiling_whatever_the_model_says(tmp_path):
    model = Model(new=())  # nothing after the first source is new
    result = research(
        QUESTION, wiki=Wiki(tmp_path), where=["code", "docs", "vault"], max_sources=5,
        chat=model, selection="fixed",
    )
    assert len(model.steps()) == 15
    assert result.where == ["code", "docs", "vault"]
    assert [s.url for s in result.sources] == [
        f"file:///{p}/{i}.md" for p in ("code", "docs", "vault") for i in range(1, 6)
    ]
    assert result.selection == "fixed" and result.skipped == {} and result.stopped == {}


SCORES = {"code": 0.0, "docs": 0.0, "vault": 0.0}


@pytest.fixture
def scores(monkeypatch):
    table = dict(SCORES)
    monkeypatch.setattr(synth, "best_local_score", lambda place, q, *, roots=None: table[place])
    monkeypatch.setattr(
        synth, "_web_sources",
        lambda q, *, max_sources, **kw: (iter(pages("web", max_sources)), {}, None),
    )
    for var in (synth.LOCAL_FLOOR_ENV, synth.LOCAL_STRONG_ENV, synth.SELECTION_ENV):
        monkeypatch.delenv(var, raising=False)
    return table


def ask_unnamed(tmp_path, monkeypatch, places, question=QUESTION, **kw):
    """The caller gave no `where`: the default is `places`, and the selection may drop from it."""
    monkeypatch.setattr(synth, "EVIDENCE_WHERE", tuple(places))
    return ask(tmp_path, question, **kw)


def ask(tmp_path, question=QUESTION, **kw):
    kw.setdefault("selection", "evidence")
    kw.setdefault("max_sources", 1)
    model = kw.pop("chat", None) or Model()
    return research(question, wiki=Wiki(tmp_path), chat=model, **kw), model


def test_evidence_stops_a_place_after_two_sources_with_nothing_new(tmp_path):
    result, model = ask(tmp_path, where=["code"], max_sources=8, chat=Model(new=(1,)))
    assert len(model.steps()) == 3  # 1 new, 2 and 3 add nothing
    assert result.stopped == {"code": 3}
    assert len(result.sources) == 3


def test_a_new_claim_resets_the_count_and_the_ceiling_still_holds(tmp_path):
    result, model = ask(tmp_path, where=["code"], max_sources=8, chat=Model(new=(1, 3)))
    assert len(model.steps()) == 5 and result.stopped == {"code": 5}
    result, model = ask(tmp_path, where=["docs"], max_sources=4, chat=Model(new=(1, 2, 3, 4)))
    assert len(model.steps()) == 4 and result.stopped == {}


def test_a_reply_that_cannot_be_read_counts_as_a_source_with_nothing_new():
    report = synth._place_run(
        QUESTION, "code", pages("code", 5), max_sources=5, chat=lambda m: "not json",
        wiki_pages=[], stop=SELECTIONS["evidence"].stop,
    )
    assert len(report.sources) == 2 and report.stopped


def test_a_local_place_under_the_floor_is_skipped_with_its_reason(tmp_path, scores, monkeypatch):
    scores.update(code=9.0, docs=0.5)
    result, _ = ask_unnamed(tmp_path, monkeypatch, ["code", "docs"])
    assert result.where == ["code"]
    assert "0.5" in result.skipped["docs"] and "floor" in result.skipped["docs"]
    assert result.selection == "evidence"


def test_the_web_is_skipped_when_a_local_place_is_strong_and_nothing_outside_is_asked(
    tmp_path, scores, monkeypatch
):
    scores.update(code=25.0)
    result, _ = ask_unnamed(tmp_path, monkeypatch, ["web", "code"])
    assert result.where == ["code"] and "web" in result.skipped


@pytest.mark.parametrize(
    "question",
    ["what is the latest guest door change", "le prix de la porte", "la dernière version",
     "des actualités sur la porte", "comparer la porte en ligne", "who changed it today",
     "aujourd'hui, comment la porte vérifie"],
)
def test_a_word_asking_for_the_outside_world_keeps_the_web(
    tmp_path, scores, monkeypatch, question
):
    scores.update(code=25.0)
    result, _ = ask_unnamed(tmp_path, monkeypatch, ["web", "code"], question)
    assert result.where == ["web", "code"] and result.skipped == {}


def test_a_middling_local_score_keeps_the_web(tmp_path, scores, monkeypatch):
    scores.update(code=synth.DEFAULT_LOCAL_STRONG - 0.1)
    result, _ = ask_unnamed(tmp_path, monkeypatch, ["web", "code"])
    assert result.where == ["web", "code"]


def test_a_where_the_caller_gave_is_never_skipped(tmp_path, scores):
    scores.update(code=25.0, docs=0.0)
    result, _ = ask(tmp_path, where=["web", "code", "docs"])
    assert result.where == ["web", "code", "docs"] and result.skipped == {}


def test_an_omitted_where_reads_the_default(tmp_path, scores):
    result, _ = ask(tmp_path, selection="fixed")
    assert result.where == list(synth.DEFAULT_WHERE) and result.skipped == {}


def test_evidence_with_no_where_weighs_the_local_places_too(tmp_path, scores):
    # Live 2026-10-31: evidence with no `where` read the web only, so a question
    # about pronis was answered from hotel check-in pages.
    scores.update(code=10.0, docs=5.0)
    result, _ = ask(tmp_path)
    assert result.where == ["web", "code", "docs"] and result.skipped == {}
    scores.update(code=25.0)
    result, _ = ask(tmp_path)
    assert result.where == ["code", "docs"] and set(result.skipped) == {"web"}


def test_never_every_place_is_skipped(tmp_path, scores):
    scores.update(code=0.4, docs=1.2, vault=0.1)
    kept, skipped = SELECTIONS["evidence"].places(QUESTION, ["code", "docs", "vault"], False, None)
    assert kept == ["docs"] and set(skipped) == {"code", "vault"}


def test_floor_and_bar_are_settings_read_when_called(tmp_path, scores, monkeypatch):
    scores.update(code=5.0, docs=3.0)
    monkeypatch.setenv(synth.LOCAL_FLOOR_ENV, "4")
    kept, skipped = SELECTIONS["evidence"].places(QUESTION, ["web", "code", "docs"], False, None)
    assert kept == ["web", "code"] and "docs" in skipped
    monkeypatch.setenv(synth.LOCAL_STRONG_ENV, "5")
    kept, skipped = SELECTIONS["evidence"].places(QUESTION, ["web", "code", "docs"], False, None)
    assert kept == ["code"] and set(skipped) == {"web", "docs"}
    monkeypatch.setenv(synth.LOCAL_FLOOR_ENV, "lots")
    with pytest.raises(SynthError, match=synth.LOCAL_FLOOR_ENV):
        SELECTIONS["evidence"].places(QUESTION, ["code"], False, None)


def test_an_unreadable_local_place_is_kept_so_the_run_reports_it(monkeypatch):
    def boom(place, q, *, roots=None):
        raise synth.LocalError("no root")

    monkeypatch.setattr(synth, "best_local_score", boom)
    kept, skipped = SELECTIONS["evidence"].places(QUESTION, ["code"], False, None)
    assert kept == ["code"] and skipped == {}


def test_the_selection_is_the_setting_unless_the_call_names_one(tmp_path, scores, monkeypatch):
    assert synth.resolve_selection().name == "evidence"
    monkeypatch.setenv(synth.SELECTION_ENV, "fixed")
    assert synth.resolve_selection().name == "fixed"
    assert synth.resolve_selection("evidence").name == "evidence"
    monkeypatch.setenv(synth.SELECTION_ENV, "luck")
    with pytest.raises(SynthError, match="luck"):
        research(QUESTION, wiki=Wiki(tmp_path), chat=Model())


def test_a_third_selection_is_only_a_new_object(tmp_path, scores):
    last_only = Selection(
        "last", lambda q, w, given, roots: (list(w)[-1:], {p: "not last" for p in list(w)[:-1]}),
        lambda report, step: True,
    )
    result, model = ask(tmp_path, where=["code", "docs"], max_sources=3, selection=last_only)
    assert result.selection == "last" and result.where == ["docs"]
    assert result.skipped == {"code": "not last"} and len(model.steps()) == 1
