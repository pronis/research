"""Extended depth: the question split into angles, the web read once per angle.

Same seams as the rest of the suite: an in-process web server, ``search_fn`` and a
scripted model through ``chat``; every assertion counts calls or reads a prompt.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from http.server import BaseHTTPRequestHandler

import pytest

from research import synth
from research.fetch import FetchedPage
from research.polite import RateLimiter
from research.synth import (
    ANGLE_CHARS,
    ANGLES_PROMPT,
    MAX_ANGLES,
    PRESENT_PROMPT,
    PRESENT_PROMPT_ONE_PLACE,
    SynthError,
    present_prompt,
    research,
    split_angles,
)
from research.wiki import Wiki

from .conftest import strip_ratings

PRESENTERS = (PRESENT_PROMPT, PRESENT_PROMPT_ONE_PLACE)
QUESTION = "what replaced flake8 and isort in python linting"
ANGLE_1 = "what is ruff and what does it replace"
ANGLE_2 = "what are the limits of ruff compared with flake8 plugins"
ANGLES = json.dumps({"angles": [ANGLE_1, ANGLE_2]})


def page(name: str) -> bytes:
    return f"""<html><body><article><h1>{name}</h1>
<p>The {name} page states a verifiable fact about {name}, written out in full so that the
reader can check it against the source without any other context at all.</p>
<p>It adds a second paragraph on {name} so that the extractor keeps the article body
and does not mistake it for navigation or a footer of some kind.</p>
</article></body></html>""".encode()


PAGES = {f"/{name}": page(name) for name in ("a", "b", "c")}


class WebHandler(BaseHTTPRequestHandler):
    hits: Counter = Counter()

    def do_GET(self):  # noqa: N802
        type(self).hits[self.path] += 1
        body = PAGES.get(self.path)
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body or b"")

    def log_message(self, *args):
        pass


class Model:
    """Answers the angles call, each step from the one source it was shown, the presenter."""

    def __init__(self, angles_reply: str = ANGLES):
        self.angles_reply = angles_reply
        self.angle_calls = 0
        self.steps: list[str] = []
        self.step_questions: list[str] = []
        self.presents: list[list[dict[str, str]]] = []

    def __call__(self, messages):
        system = messages[0]["content"]
        if system == ANGLES_PROMPT:
            self.angle_calls += 1
            return self.angles_reply
        if system.startswith(PRESENTERS):
            self.presents.append(messages)
            return json.dumps({"digest": "One merged answer.", "order": []})
        shown = messages[-1]["content"]
        n, url = re.findall(r"SOURCE (\d+) (\S+)", shown)[-1]
        name = url.rsplit("/", 1)[1]
        self.steps.append(url)
        self.step_questions.append(shown.split("\n", 1)[0])
        return json.dumps({
            "digest": f"{name} digest",
            "claims": [{
                "text": f"Claim from {name}.", "source": int(n),
                "quote": f"states a verifiable fact about {name}",
            }],
        })


@pytest.fixture(autouse=True)
def fresh_hits():
    WebHandler.hits = Counter()


def searcher(base_url: str, by_query: dict[str, list[str]], asked: list[str]):
    def search_fn(query, **kwargs):
        asked.append(query)
        return [{"title": n, "href": f"{base_url}/{n}", "body": n} for n in by_query[query]]

    return search_fn


def run(base_url, model, by_query, asked, **kw):
    return research(
        QUESTION, chat=model, max_sources=kw.pop("max_sources", 2),
        search_kwargs={"search_fn": searcher(base_url, by_query, asked), "limiter": RateLimiter(0)},
        limiter=RateLimiter(0), where=["web"], **kw,
    )


# --- the angles -----------------------------------------------------------------


def test_the_angles_are_the_distinct_usable_strings_the_model_named_up_to_four():
    reply = json.dumps({"angles": [
        "  alpha   one ", "Alpha one", "", 7, None, "beta", "gamma", "delta", "epsilon",
    ]})
    angles = split_angles(QUESTION, lambda m: f"```json\n{reply}\n```")
    assert angles == ["alpha one", "beta", "gamma", "delta"]
    assert len(angles) == MAX_ANGLES


def test_an_angle_is_cut_to_a_search_query_length():
    (angle,) = split_angles(QUESTION, lambda m: json.dumps({"angles": ["w " * 500]}))
    assert len(angle) == ANGLE_CHARS


def test_the_angles_call_shows_the_model_the_question_and_asks_for_json():
    seen = []
    split_angles(QUESTION, lambda m: seen.append(m) or ANGLES)
    assert seen[0][0]["content"] == ANGLES_PROMPT
    assert QUESTION in seen[0][1]["content"]


@pytest.mark.parametrize(
    "reply", ["no idea", "", '{"angles": []}', '{"angles": [1, " "]}', '{"angles": "x"}', "[]"]
)
def test_a_reply_with_no_usable_angle_falls_back_to_the_question(reply):
    assert split_angles(QUESTION, lambda m: reply) == [QUESTION]


# --- the run --------------------------------------------------------------------


def test_the_web_is_read_once_per_angle_and_a_page_both_found_is_read_once(make_server):
    asked: list[str] = []
    model = Model()
    with make_server(WebHandler) as base:
        result = run(base, model, {ANGLE_1: ["a", "b"], ANGLE_2: ["b", "c"]}, asked,
                     depth="extended")
    assert asked == [ANGLE_1, ANGLE_2]
    assert result.depth == "extended" and result.angles == [ANGLE_1, ANGLE_2]
    # Two pages under the first angle, only the new one under the second: three
    # model calls, not four, and the shared page was not even fetched twice.
    assert [url.rsplit("/", 1)[1] for url in model.steps] == ["a", "b", "c"]
    assert WebHandler.hits["/b"] == 1
    assert model.angle_calls == 1
    assert [s.url.rsplit("/", 1)[1] for s in result.sources] == ["a", "b", "c"]
    assert {c.text for c in result.page.claims} == {f"Claim from {n}." for n in "abc"}


def test_each_angle_is_what_its_steps_ask_and_the_presenter_labels_every_report(make_server):
    model = Model()
    with make_server(WebHandler) as base:
        run(base, model, {ANGLE_1: ["a"], ANGLE_2: ["c"]}, [], depth="extended")
    assert model.step_questions[0].endswith(ANGLE_1) and model.step_questions[1].endswith(ANGLE_2)
    (presented,) = model.presents
    content = presented[-1]["content"]
    assert content.startswith(f"QUESTION: {QUESTION}")
    assert f"ANGLE: {ANGLE_1}" in content and f"ANGLE: {ANGLE_2}" in content
    assert "ANGLE" in presented[0]["content"]


def test_a_normal_prompt_has_no_angle_and_the_prompt_it_always_had():
    report = synth.PlaceReport("web", digest="d")
    messages, _ = present_prompt(QUESTION, [report])
    assert messages[0]["content"] == PRESENT_PROMPT_ONE_PLACE
    assert "ANGLE" not in messages[1]["content"]


def test_normal_depth_asks_no_angles_and_searches_the_question_once(make_server):
    asked: list[str] = []
    model = Model()
    with make_server(WebHandler) as base:
        result = run(base, model, {QUESTION: ["a", "b"]}, asked)
    assert asked == [QUESTION] and model.angle_calls == 0
    assert result.depth == "normal" and result.angles == []
    assert all("ANGLE" not in m[-1]["content"] for m in model.presents)


def test_a_bad_angles_reply_runs_the_question_alone(make_server):
    asked: list[str] = []
    model = Model(angles_reply="sorry, no JSON today")
    with make_server(WebHandler) as base:
        result = run(base, model, {QUESTION: ["a"]}, asked, depth="extended")
    assert asked == [QUESTION] and result.angles == [QUESTION]
    assert "ANGLE" in model.presents[0][-1]["content"]


def test_the_critic_ranks_each_angles_results(make_server):
    critic_asked: list[str] = []

    def critic(messages):
        critic_asked.append(messages[-1]["content"])
        return '{"ranked": []}'  # nothing usable: search order stands

    with make_server(WebHandler) as base:
        result = run(base, Model(), {ANGLE_1: ["a"], ANGLE_2: ["c"]}, [],
                     depth="extended", critic=True, critic_chat=critic)
    assert len(critic_asked) == 2
    assert ANGLE_1 in critic_asked[0] and ANGLE_2 in critic_asked[1]
    assert result.critic_error is not None


def test_local_places_read_the_question_once_however_many_angles(make_server, monkeypatch):
    asked_local: list[str] = []

    def read_local(place, question, *, max_sources, roots=None):
        asked_local.append(question)
        return [FetchedPage(url="file:///docs/a.md", text="DOCS-ONLY states a verifiable fact "
                            "about docs, long enough to count.", fetched_at="2026-10-31")]

    monkeypatch.setattr(synth, "read_local", read_local)

    class LocalModel(Model):
        def __call__(self, messages):
            if "DOCS-ONLY" in messages[-1]["content"] and messages[0]["content"] != ANGLES_PROMPT:
                return json.dumps({"digest": "d", "claims": [{
                    "text": "Docs claim.", "source": 1,
                    "quote": "states a verifiable fact about docs"}]})
            return super().__call__(messages)

    with make_server(WebHandler) as base:
        result = research(
            QUESTION, chat=LocalModel(), max_sources=1, where=["web", "docs"], depth="extended",
            search_kwargs={"search_fn": searcher(base, {ANGLE_1: ["a"], ANGLE_2: ["c"]}, []),
                           "limiter": RateLimiter(0)},
            limiter=RateLimiter(0),
        )
    assert asked_local == [QUESTION]
    assert result.where == ["web", "docs"]


# --- the setting ------------------------------------------------------------------


@pytest.mark.parametrize("bad", ["deep", "EXTENDED", "3"])
def test_a_depth_that_is_not_normal_or_extended_is_refused_before_any_work(bad, monkeypatch):
    def never(messages):
        raise AssertionError("the model must not be called")

    with pytest.raises(SynthError, match="depth must be one of normal, extended"):
        research(QUESTION, chat=never, depth=bad)
    monkeypatch.setenv(synth.DEPTH_ENV, bad)
    with pytest.raises(SynthError, match="depth must be one of"):
        research(QUESTION, chat=never)


def test_the_depth_setting_is_read_when_called_and_an_argument_wins(make_server, monkeypatch):
    monkeypatch.setenv(synth.DEPTH_ENV, "extended")
    model = Model()
    with make_server(WebHandler) as base:
        result = run(base, model, {ANGLE_1: ["a"], ANGLE_2: ["c"]}, [])
        assert result.depth == "extended"
        result = run(base, model, {QUESTION: ["a"]}, [], depth="normal")
    assert result.depth == "normal" and result.angles == []


def test_the_default_depth_is_normal(monkeypatch):
    monkeypatch.delenv(synth.DEPTH_ENV, raising=False)
    assert synth.resolve_depth() == "normal"
    assert synth.DEPTHS == ("normal", "extended")


# --- ask --no-save ----------------------------------------------------------------

CLAIM_KEYS = {"text", "url", "quote", "rating", "weak"}


def _cli_ask(wiki, base, **kw):
    from research.cli import cmd_ask

    return cmd_ask(
        wiki, QUESTION, chat=Model(), max_sources=2,
        search_kwargs={"search_fn": searcher(base, {ANGLE_1: ["a"], ANGLE_2: ["c"]}, []),
                       "limiter": RateLimiter(0)},
        where=["web"], depth="extended", **kw,
    )


def test_ask_carries_depth_angles_digest_and_claims_in_both_modes(make_server, tmp_path):
    with make_server(WebHandler) as base:
        saved = _cli_ask(Wiki(tmp_path / "review" / "wiki"), base)
        unsaved = _cli_ask(None, base)
    for out in (saved, unsaved):
        assert out["depth"] == "extended" and out["angles"] == [ANGLE_1, ANGLE_2]
        assert out["digest"] == "One merged answer."
        assert len(out["claims"]) == 2
        for claim in out["claims"]:
            assert set(claim) == CLAIM_KEYS
            assert claim["url"].startswith("http://") and claim["quote"].startswith("states a")
    assert [c["text"] for c in saved["claims"]] == [c["text"] for c in unsaved["claims"]]


def test_a_paraphrased_claim_has_a_null_quote(make_server, tmp_path):
    from research.cli import cmd_ask

    class Paraphrase(Model):
        def __call__(self, messages):
            reply = super().__call__(messages)
            data = json.loads(reply)
            for claim in data.get("claims", []):
                claim["quote"] = None
            return json.dumps(data) if "claims" in data else reply

    with make_server(WebHandler) as base:
        out = cmd_ask(
            None, QUESTION, chat=Paraphrase(), max_sources=1, where=["web"],
            search_kwargs={"search_fn": searcher(base, {QUESTION: ["a"]}, []),
                           "limiter": RateLimiter(0)},
        )
    (claim,) = out["claims"]
    assert (claim["text"], claim["url"], claim["quote"]) == ("Claim from a.", f"{base}/a", None)
    assert claim["rating"]


def test_no_save_writes_nothing_and_commits_nothing_and_keeps_no_question(
    make_server, tmp_path, monkeypatch
):
    import research.cli as cli

    review = tmp_path / "review"
    wiki_dir = review / "wiki"
    wrote = []
    monkeypatch.setattr(cli.ReviewDir, "write", lambda *a, **k: wrote.append(a))
    monkeypatch.setattr(sys, "orig_argv", ["pronis-research", "ask", QUESTION, "--no-save"])
    with make_server(WebHandler) as base:
        out = _cli_ask(None, base)
    assert wrote == [] and not review.exists()
    assert out["markdown"].startswith("---\ntitle: ") and "## Claims" in out["markdown"]
    rows = [json.loads(line) for line in cli.RUNS.read_text().splitlines()]
    assert [r["status"] for r in rows] == ["running", "done"]
    assert all(r["question"] is None for r in rows)
    assert QUESTION not in cli.RUNS.read_text()
    assert rows[0]["argv"] == ["pronis-research", "ask", "<question>", "--no-save"]
    assert rows[1]["depth"] == "extended"
    assert not wiki_dir.exists()


def test_a_saved_ask_still_commits_and_records_the_question(make_server, tmp_path):
    import research.cli as cli

    wiki = Wiki(tmp_path / "review" / "wiki")
    with make_server(WebHandler) as base:
        out = _cli_ask(wiki, base)
    assert wiki.path(out["slug"]).read_text() == strip_ratings(out["markdown"])
    assert json.loads(cli.RUNS.read_text().splitlines()[0])["question"] == QUESTION[:120]


def test_the_cli_flags_reach_the_run_and_no_save_leaves_the_wiki_dir_alone(tmp_path, monkeypatch):
    import research.cli as cli

    seen = {}

    def fake(wiki, question, **kw):
        seen.update(wiki=wiki, **kw)
        return {"ok": True}

    monkeypatch.setattr(cli, "cmd_ask", fake)
    target = tmp_path / "never"
    assert cli.main(["ask", "q", "--wiki", str(target), "--no-save", "--depth", "extended"]) == 0
    assert seen["wiki"] is None and seen["depth"] == "extended" and not target.exists()
    assert cli.main(["ask", "q", "--wiki", str(target)]) == 0
    assert seen["wiki"] is not None and seen["depth"] is None and target.exists()


def test_the_cli_refuses_an_unknown_depth():
    from research.cli import _build_parser

    with pytest.raises(SystemExit):
        _build_parser().parse_args(["ask", "q", "--depth", "deep"])



# --- many sites ------------------------------------------------------------------


def test_a_site_read_twice_waits_behind_the_other_sites(make_server, monkeypatch):
    """A deep research on a product read mostly the project's own site and restated its
    README (2026-11-11): past two pages from one site, its other pages go to the back."""
    monkeypatch.delenv(synth.PER_SITE_ENV, raising=False)
    asked: list[str] = []
    model = Model()
    with make_server(WebHandler) as base:
        other = base.replace("127.0.0.1", "localhost")
        assert other != base

        def search_fn(query, **kwargs):
            asked.append(query)
            return [{"title": u, "href": u, "body": u}
                    for u in (f"{base}/a", f"{base}/b", f"{base}/c", f"{other}/a")]

        research(QUESTION, chat=model, max_sources=3, where=["web"], limiter=RateLimiter(0),
                 search_kwargs={"search_fn": search_fn, "limiter": RateLimiter(0)})
    assert model.steps == [f"{base}/a", f"{base}/b", f"{other}/a"]


def test_one_site_alone_is_still_read_whole():
    results = [synth.SearchResult(title="", url=f"https://docs.ruff.rs/{n}", snippet="")
               for n in "abc"]
    assert synth.spread_sites(results, set(), 2) == results
    # docs.ruff.rs and www.ruff.rs are one site; a page an earlier angle read counts.
    mixed = [*results, synth.SearchResult(title="", url="https://astral.sh/x", snippet="")]
    assert [r.url for r in synth.spread_sites(mixed, {"https://www.ruff.rs/y"}, 2)] == [
        "https://docs.ruff.rs/a", "https://astral.sh/x", "https://docs.ruff.rs/b",
        "https://docs.ruff.rs/c"]


def test_the_angles_ask_what_others_say_about_a_product():
    assert "reviews" in ANGLES_PROMPT and "comparisons" in ANGLES_PROMPT


def test_a_single_place_digest_is_asked_to_answer_without_naming_the_place():
    # Every lent or standalone run reads the web alone: "according to the web place" is noise.
    one = present_prompt(QUESTION, [synth.PlaceReport("web", digest="d")])[0][0]["content"]
    assert one == PRESENT_PROMPT_ONE_PLACE
    assert "which place" not in one and "without naming a place" in one
    # Several angles of one place are still one place.
    angled = [synth.PlaceReport("web", digest="d", angle=a) for a in ("A", "B")]
    angled_system = present_prompt(QUESTION, angled)[0][0]["content"]
    assert angled_system.startswith(PRESENT_PROMPT_ONE_PLACE)


def test_a_several_place_digest_keeps_saying_which_place_a_finding_comes_from():
    many = [synth.PlaceReport("web", digest="d"), synth.PlaceReport("docs", digest="d")]
    system = present_prompt(QUESTION, many)[0][0]["content"]
    assert system == PRESENT_PROMPT
    assert "saying which place a finding comes from" in system


# --- one angle's failed search leaves the others -----------------------------------------
FOUR = ["angle one", "angle two", "angle three", "angle four"]


def failing_searcher(base_url, by_query, asked, failing):
    ok = searcher(base_url, by_query, asked)

    def search_fn(query, **kwargs):
        if query in failing:
            asked.append(query)
            raise RuntimeError("No results found.")
        return ok(query, **kwargs)

    return search_fn


def run_four(base, model, failing, asked):
    by_query = {"angle two": ["a"], "angle three": ["b"], "angle four": ["c"]}
    return research(
        QUESTION, chat=model, max_sources=1, depth="extended", where=["web"],
        search_kwargs={
            "search_fn": failing_searcher(base, by_query, asked, failing),
            "limiter": RateLimiter(0),
        },
        limiter=RateLimiter(0),
    )


def test_a_failed_search_in_one_of_four_angles_still_reads_the_others(make_server):
    asked: list[str] = []
    model = Model(angles_reply=json.dumps({"angles": FOUR}))
    with make_server(WebHandler) as base:
        result = run_four(base, model, {"angle one"}, asked)
    assert asked == FOUR
    assert [url.rsplit("/", 1)[1] for url in model.steps] == ["a", "b", "c"]
    assert {c.text for c in result.page.claims} == {f"Claim from {n}." for n in "abc"}
    assert result.place_errors == {"web": "search failed: No results found."}


def test_every_angle_failing_names_the_search_error(make_server):
    asked: list[str] = []
    model = Model(angles_reply=json.dumps({"angles": FOUR}))
    with make_server(WebHandler) as base:
        with pytest.raises(SynthError, match="nothing readable.*web: search failed: No results"):
            run_four(base, model, set(FOUR), asked)
    assert asked == FOUR
