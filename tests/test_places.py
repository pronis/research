"""One pass per place, then a presenter the code cannot skip.

The local readers are replaced at `synth.read_local`, the seam `research()`
calls, and the model is a fake that answers each step from the one source it
was shown — so every assertion here is about what a prompt held.
"""

from __future__ import annotations

import json

import pytest

from research import synth
from research.fetch import FetchedPage
from research.local import LocalError
from research.synth import (
    PRESENT_PROMPT,
    PRESENT_PROMPT_ONE_PLACE,
    SYSTEM_PROMPT,
    SynthError,
    research,
)
from research.wiki import Wiki

PRESENTERS = (PRESENT_PROMPT, PRESENT_PROMPT_ONE_PLACE)
QUESTION = "how does the gateway start a research run"
TEXT = {
    "code": "CODE-ONLY the gateway spawns the research CLI as a subprocess.",
    "docs": "DOCS-ONLY the research tab shows each finished page as a panel.",
    "vault": "VAULT-ONLY a private note about research habits.",
}


def pages_for(place, question, *, max_sources, roots=None):
    return [FetchedPage(url=f"file:///{place}/note.md", text=TEXT[place], fetched_at="2026-10-23")]


class Model:
    """Step replies cite the one source shown; the presenter reply is scripted."""

    def __init__(self, present_reply=None):
        self.calls: list[list[dict[str, str]]] = []
        self.present_reply = present_reply

    def __call__(self, messages):
        self.calls.append(messages)
        if messages[0]["content"] in PRESENTERS:
            if isinstance(self.present_reply, list):
                return self.present_reply.pop(0)
            if self.present_reply is not None:
                return self.present_reply
            return json.dumps({"digest": "Presented answer.", "order": []})
        shown = messages[-1]["content"]
        place = next(p for p, text in TEXT.items() if text in shown)
        return json.dumps({
            "digest": f"{place} digest",
            "claims": [{"text": f"{place} claim", "source": 1, "quote": TEXT[place][:20]}],
        })

    def steps(self):
        return [m[-1]["content"] for m in self.calls if m[0]["content"] == SYSTEM_PROMPT]

    def presents(self):
        return [m[-1]["content"] for m in self.calls if m[0]["content"] in PRESENTERS]


@pytest.fixture(autouse=True)
def local_pages(monkeypatch):
    monkeypatch.setattr(synth, "read_local", pages_for)


def test_each_place_is_its_own_pass_and_no_prompt_holds_two_places_sources(tmp_path):
    model = Model()
    result = research(QUESTION, wiki=Wiki(tmp_path), where=["code", "docs", "vault"], chat=model)

    steps = model.steps()
    assert len(steps) == 3
    for step in steps:
        held = [place for place, text in TEXT.items() if text in step]
        assert len(held) == 1, held
        # Every pass starts from an empty report, never the previous place's.
        assert "DIGEST: (nothing yet)" in step
    assert result.where == ["code", "docs", "vault"]
    assert [s.url for s in result.sources] == [
        "file:///code/note.md", "file:///docs/note.md", "file:///vault/note.md"
    ]


def test_the_presenter_runs_last_and_sees_claims_never_sources(tmp_path):
    model = Model()
    research(QUESTION, wiki=Wiki(tmp_path), where=["code", "docs"], chat=model)

    presents = model.presents()
    assert len(presents) == 1
    assert model.calls[-1][0]["content"] == PRESENT_PROMPT  # two places: the several-places prompt
    shown = presents[0]
    assert "code claim" in shown and "docs claim" in shown
    assert not any(text in shown for text in TEXT.values())


def test_the_presenter_runs_even_for_one_place(tmp_path):
    model = Model()
    research(QUESTION, wiki=Wiki(tmp_path), where=["code"], chat=model)
    assert len(model.presents()) == 1


def test_the_page_digest_and_order_come_from_the_presenter_alone(tmp_path):
    # c2 is docs, c1 code, c3 vault; c9 is invented and c3 is left out.
    reply = json.dumps({"digest": "Docs first, then code.", "order": ["c2", "c9", "c1", "c2"]})
    result = research(
        QUESTION, wiki=Wiki(tmp_path), where=["code", "docs", "vault"], chat=Model(reply)
    )

    assert result.page.digest == "Docs first, then code."
    assert [c.text for c in result.page.claims] == ["docs claim", "code claim", "vault claim"]


@pytest.mark.parametrize(
    "reply",
    ["not json", json.dumps({"order": ["c1"]}), json.dumps({"digest": "  "}), json.dumps([1])],
)
def test_a_presenter_without_a_digest_fails_the_run_and_saves_nothing(tmp_path, reply):
    wiki = Wiki(tmp_path)
    model = Model(reply)
    with pytest.raises(SynthError, match="presenter"):
        research(QUESTION, wiki=wiki, slug="gateway", where=["code"], chat=model)
    assert not wiki.path("gateway").exists()
    assert len(model.presents()) == 2


@pytest.mark.parametrize("bad", ["", json.dumps({"digest": ""})])
def test_one_unusable_presenter_reply_is_asked_again_and_the_run_kept(tmp_path, bad):
    # 2026-11-11: an empty presenter reply ended a 3-minute lent run that had 29 claims.
    model = Model([bad, json.dumps({"digest": "Second try.", "order": []})])
    result = research(QUESTION, wiki=Wiki(tmp_path), where=["code"], chat=model)
    assert result.page.digest == "Second try."
    assert len(model.presents()) == 2


def test_a_prose_presenter_reply_citing_claims_is_kept_as_the_digest(tmp_path):
    # Shape of exchange 9522 (2026-11-11): the presenter answered in prose, citing ids
    # in brackets, and the run threw away its 96 claims.
    prose = (
        "The gateway starts research as a subprocess (c1). The tab shows each page "
        "as a panel (c2, c1, c9)."
    )
    model = Model(prose)
    result = research(QUESTION, wiki=Wiki(tmp_path), where=["code", "docs", "vault"], chat=model)

    assert result.page.digest == (
        "The gateway starts research as a subprocess. The tab shows each page as a panel."
    )
    assert [c.text for c in result.page.claims] == ["code claim", "docs claim", "vault claim"]
    assert len(model.presents()) == 1


def test_prose_citing_no_claim_is_still_no_digest(tmp_path):
    model = Model("Here is what I found, without any citation.")
    with pytest.raises(SynthError, match="presenter"):
        research(QUESTION, wiki=Wiki(tmp_path), where=["code"], chat=model)


def test_the_critic_never_sees_a_local_place(tmp_path):
    def critic_chat(messages):
        raise AssertionError("the critic was called for a local place")

    research(
        QUESTION, wiki=Wiki(tmp_path), where=["vault"], chat=Model(),
        critic=True, critic_chat=critic_chat,
    )


def test_a_place_that_cannot_be_read_is_reported_and_the_others_still_run(
    tmp_path, monkeypatch
):
    def reader(place, question, *, max_sources, roots=None):
        if place == "vault":
            raise LocalError("no vault here")
        return pages_for(place, question, max_sources=max_sources)

    monkeypatch.setattr(synth, "read_local", reader)
    result = research(QUESTION, wiki=Wiki(tmp_path), where=["vault", "code"], chat=Model())
    assert result.place_errors == {"vault": "no vault here"}
    assert [c.text for c in result.page.claims] == ["code claim"]


@pytest.mark.parametrize("where", [[], ["moon"], ["code", "moon"]])
def test_where_names_known_places_only(tmp_path, where):
    with pytest.raises(SynthError, match="where"):
        research(QUESTION, wiki=Wiki(tmp_path), where=where, chat=Model())


def test_a_claim_kept_at_one_step_is_not_also_unverified_from_another():
    # Live 2026-10-24: a vault page listed a claim under Claims and again under
    # open questions, because a later step restated it with a source out of range.
    text = "the setup note excludes the build output"
    replies = iter([
        json.dumps({"digest": "d", "claims": [{"text": text, "source": 1}]}),
        json.dumps({"digest": "d", "claims": [{"text": text.upper(), "source": 9}]}),
    ])
    pages = [
        FetchedPage(url=f"file:///vault/{n}.md", text="note", fetched_at="2026-10-24")
        for n in (1, 2)
    ]
    report = synth._place_run(
        QUESTION, "vault", pages, max_sources=2, chat=lambda _: next(replies), wiki_pages=[]
    )
    assert [c.text for c in report.claims] == [text]
    assert report.unverified == []


def test_each_step_is_printed_as_it_happens_only_when_asked(tmp_path, monkeypatch, capsys):
    """A run showed one fixed line for 24 minutes while every source timed out
    (2026-11-11): with ``PRONIS_RESEARCH_PROGRESS`` set, each step reaches stderr at once."""
    research(QUESTION, wiki=Wiki(tmp_path / "quiet"), where=["code"], chat=Model())
    assert capsys.readouterr().err == ""

    monkeypatch.setenv("PRONIS_RESEARCH_PROGRESS", "1")
    model = Model()

    def slow_docs(messages):
        if TEXT["docs"] in messages[-1]["content"]:
            raise synth.SynthTimeout("context proxy did not answer: timed out")
        return model(messages)

    research(QUESTION, wiki=Wiki(tmp_path / "loud"), where=["code", "docs"], chat=slow_docs)
    assert capsys.readouterr().err.splitlines() == [
        "progress: Searching our code",
        "progress: Reading file:///code/note.md",
        "progress: 1 new claim from file:///code/note.md",
        "progress: Searching our documents",
        "progress: Reading file:///docs/note.md",
        "progress: Dropped file:///docs/note.md: context proxy did not answer: timed out",
        "progress: Writing the report from 1 claim",
    ]


@pytest.mark.parametrize("blog_first", [True, False])
def test_a_duplicate_keeps_the_stronger_source_whatever_the_reading_order(blog_first):
    from research.rating import load_rules

    text = "the gateway starts a research run per question"
    blog = FetchedPage(url="https://someone.medium.com/post", text=text, fetched_at="2026-12-28")
    docs = FetchedPage(url="https://docs.python.org/3/x.html", text=text, fetched_at="2026-12-28")
    pages = [blog, docs] if blog_first else [docs, blog]
    reply = lambda n: json.dumps({"digest": "d", "claims": [{"text": text, "source": n}]})  # noqa: E731
    replies = iter([reply(1), reply(2)])
    rules = load_rules()
    report = synth._place_run(
        QUESTION, "web", pages, max_sources=2, chat=lambda _: next(replies), wiki_pages=[],
        rules=rules,
    )
    assert [c.source_url for c in report.claims] == [docs.url]
