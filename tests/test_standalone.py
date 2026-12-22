"""Research run by the desktop app on its own: the person's endpoint and key, no context.

The fake model server is the same shape as an OpenAI-compatible endpoint (OpenRouter, Ollama's
`/v1`): a bearer key, no knowledge of context's headers.
"""

from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler

import pytest

from research import plugin, synth
from research.cli import cmd_ask
from research.polite import RateLimiter

from .test_cli import QUESTION, REPLY, WebHandler, _scripted_search

KEY = "sk-test-not-a-real-key"


class ModelHandler(BaseHTTPRequestHandler):
    seen: list[dict] = []

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen.append({"headers": dict(self.headers), "body": body, "path": self.path})
        if self.headers.get("Authorization") != f"Bearer {KEY}":
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b"{}")
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        answer = {"choices": [{"message": {"content": REPLY}, "finish_reason": "stop"}]}
        self.wfile.write(json.dumps(answer).encode())

    def log_message(self, *args):
        pass


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    ModelHandler.seen = []
    # No lane token anywhere: reading it would fail, so a pass proves the key was the bearer.
    monkeypatch.setattr(synth, "token_path", lambda: tmp_path / "no-token")
    monkeypatch.delenv(synth.HEADERS_ENV, raising=False)


def test_the_api_key_is_the_bearer_and_the_model_is_the_persons(make_server, monkeypatch):
    with make_server(ModelHandler) as base:
        monkeypatch.setenv(synth.PROXY_ENV, base)
        monkeypatch.setenv(synth.API_KEY_ENV, KEY)
        monkeypatch.setenv(synth.MODEL_ENV, "llama3.2:3b")
        synth.proxy_chat([{"role": "user", "content": "hi"}])
    call = ModelHandler.seen[0]
    assert call["body"]["model"] == "llama3.2:3b"
    assert call["path"] == "/v1/chat/completions"


def test_a_third_party_endpoint_gets_none_of_contexts_headers(make_server, monkeypatch):
    with make_server(ModelHandler) as base:
        monkeypatch.setenv(synth.PROXY_ENV, base)
        monkeypatch.setenv(synth.API_KEY_ENV, KEY)
        synth.proxy_chat([{"role": "user", "content": "hi"}], escalate="reason")
    names = {name.lower() for name in ModelHandler.seen[0]["headers"]}
    assert not [n for n in names if n.startswith("x-pronis")]


def test_a_wrong_key_is_refused_by_the_endpoint_and_never_echoed(make_server, monkeypatch):
    with make_server(ModelHandler) as base:
        monkeypatch.setenv(synth.PROXY_ENV, base)
        monkeypatch.setenv(synth.API_KEY_ENV, "wrong-secret-value")
        with pytest.raises(synth.SynthError) as caught:
            synth.proxy_chat([{"role": "user", "content": "hi"}])
    assert "wrong-secret-value" not in str(caught.value)


def test_a_dead_endpoint_is_a_named_error_without_the_key(monkeypatch):
    monkeypatch.setenv(synth.PROXY_ENV, "http://127.0.0.1:9")
    monkeypatch.setenv(synth.API_KEY_ENV, KEY)
    with pytest.raises(synth.SynthError) as caught:
        synth.proxy_chat([{"role": "user", "content": "hi"}], timeout=2)
    assert KEY not in str(caught.value)


def test_a_key_with_a_control_character_is_refused_before_any_call(monkeypatch):
    monkeypatch.setenv(synth.API_KEY_ENV, "bad\r\nX-Evil: 1")
    with pytest.raises(synth.SynthError) as caught:
        synth.proxy_chat([{"role": "user", "content": "hi"}])
    assert "X-Evil" not in str(caught.value)


def test_without_a_key_the_lane_token_stays_the_bearer(make_server, monkeypatch, tmp_path):
    token = tmp_path / "token"
    token.write_text("lane-token\n")
    monkeypatch.delenv(synth.API_KEY_ENV, raising=False)
    monkeypatch.setattr(synth, "token_path", lambda: token)
    with make_server(ModelHandler) as base:
        monkeypatch.setenv(synth.PROXY_ENV, base)
        # The fake accepts only KEY, so the refusal shows the lane token went instead.
        with pytest.raises(synth.SynthError):
            synth.proxy_chat([{"role": "user", "content": "hi"}])
    call = ModelHandler.seen[0]
    assert call["headers"]["Authorization"] == "Bearer lane-token"
    assert {k.lower(): v for k, v in call["headers"].items()}["x-pronis-audience"] == "trusted"


def test_a_whole_web_run_goes_through_the_persons_endpoint(make_server, monkeypatch, capsys):
    monkeypatch.setenv(synth.API_KEY_ENV, KEY)
    monkeypatch.setenv(synth.MODEL_ENV, "my-model")
    monkeypatch.setenv(synth.PROGRESS_ENV, "1")
    with make_server(ModelHandler) as model, make_server(WebHandler) as web:
        monkeypatch.setenv(synth.PROXY_ENV, model)
        result = cmd_ask(
            None, QUESTION, where=("web",),
            search_kwargs={"search_fn": _scripted_search(web), "limiter": RateLimiter(0)},
        )
    assert result["digest"] == "Ruff took over."
    assert ModelHandler.seen and all(c["body"]["model"] == "my-model" for c in ModelHandler.seen)
    err = capsys.readouterr().err
    steps = [ln for ln in err.splitlines() if ln.startswith("progress: ")]
    assert steps, "a run prints its steps on stderr for the app to stream"
    assert KEY not in err


# --- the tool the app loads -------------------------------------------------------


def test_standalone_makes_every_run_the_lent_shape(monkeypatch):
    monkeypatch.delenv(plugin.STANDALONE_ENV, raising=False)
    assert plugin.ResearchTool()._for_someone_else() is False
    monkeypatch.setenv(plugin.STANDALONE_ENV, "1")
    tool = plugin.ResearchTool()
    assert tool._for_someone_else() is True
    assert tool.is_local is False  # web pages come back: the engine stamps them external
    assert set(tool.spec.parameters["properties"]) == {"question", "depth"}


def test_the_private_vault_tool_never_streams_or_runs_standalone(monkeypatch):
    monkeypatch.setenv(plugin.STANDALONE_ENV, "1")
    assert plugin.PrivateResearchTool().streams_progress is False
    assert plugin.PrivateResearchTool()._for_someone_else() is False


CHILD = (
    "import sys, os, json;"
    "print('progress: reading page one', file=sys.stderr, flush=True);"
    "print('a line that is not a step', file=sys.stderr, flush=True);"
    "print('progress: writing the answer', file=sys.stderr, flush=True);"
    "print(json.dumps({'digest': 'done', 'model': os.environ.get('PRONIS_RESEARCH_MODEL'),"
    " 'claims': [], 'sources': []}))"
)


def test_run_lent_hands_each_step_over_as_it_prints_and_returns_the_json(monkeypatch):
    monkeypatch.delenv(plugin.API_KEY_ENV, raising=False)
    got: list[str] = []
    out = plugin.run_lent([sys.executable, "-c", CHILD], 30, got.append)
    assert got == ["reading page one", "writing the answer"]
    assert json.loads(out)["model"] == plugin.LENT_MODEL  # a friend's box: context's name


def test_run_lent_keeps_the_persons_model_when_the_persons_key_is_set(monkeypatch):
    monkeypatch.setenv(plugin.API_KEY_ENV, KEY)
    monkeypatch.setenv("PRONIS_RESEARCH_MODEL", "my-model")
    for on_progress in (None, lambda text: None):
        args = [sys.executable, "-c", CHILD], 30
        out = plugin.run_lent(*args, on_progress) if on_progress else plugin.run_lent(*args)
        assert json.loads(out)["model"] == "my-model"


def test_run_lent_returns_a_result_larger_than_a_pipe_buffer(monkeypatch):
    monkeypatch.delenv(plugin.API_KEY_ENV, raising=False)
    big = (
        "import sys, json\n"
        "print('progress: reading', file=sys.stderr, flush=True)\n"
        "print(json.dumps({'digest': 'x' * 300_000, 'claims': [], 'sources': []}))\n"
        "print('progress: done', file=sys.stderr, flush=True)\n"
    )
    got: list[str] = []
    out = plugin.run_lent([sys.executable, "-c", big], 20, got.append)
    assert len(json.loads(out)["digest"]) == 300_000
    assert got == ["reading", "done"]


def test_run_lent_kills_a_run_past_its_time(monkeypatch):
    monkeypatch.delenv(plugin.API_KEY_ENV, raising=False)
    hang = "import sys, time; print('progress: slow', file=sys.stderr, flush=True); time.sleep(60)"
    out = plugin.run_lent([sys.executable, "-c", hang], 1, lambda text: None)
    assert out == ""


def test_the_tool_passes_steps_to_the_engine_and_answers(monkeypatch):
    monkeypatch.setenv(plugin.STANDALONE_ENV, "1")
    reply = json.dumps({"digest": "Ruff took over.", "claims": [], "sources": []})

    def lent(argv, timeout, on_progress=None):
        on_progress("searching the web")
        return reply

    steps: list[str] = []
    result = plugin.ResearchTool(lent=lent).execute(
        question="q", depth="extended", on_progress=steps.append
    )
    assert steps == ["searching the web"]
    assert result.success and "Ruff took over." in result.content


def test_a_standalone_run_without_a_step_listener_still_answers(monkeypatch):
    monkeypatch.setenv(plugin.STANDALONE_ENV, "1")
    reply = json.dumps({"digest": "ok", "claims": [], "sources": []})
    result = plugin.ResearchTool(lent=lambda a, t: reply).execute(question="q")
    assert result.success


def test_the_engine_side_names_match_synth():
    assert plugin.API_KEY_ENV == synth.API_KEY_ENV
    assert plugin.PROGRESS_ENV == synth.PROGRESS_ENV
    assert plugin.PROGRESS_PREFIX == synth.PROGRESS_PREFIX


def test_standalone_runs_the_bundled_package_with_the_engines_interpreter(monkeypatch):
    import sys

    from research import plugin

    monkeypatch.delenv(plugin.LENT_CLI_ENV, raising=False)
    monkeypatch.setenv(plugin.STANDALONE_ENV, "1")
    assert plugin.lent_argv("q", "normal")[:3] == [sys.executable, "-m", "research.cli"]
    monkeypatch.setenv(plugin.LENT_CLI_ENV, "mycli --x")
    assert plugin.lent_argv("q", "normal")[:2] == ["mycli", "--x"]
    monkeypatch.delenv(plugin.LENT_CLI_ENV)
    monkeypatch.delenv(plugin.STANDALONE_ENV)
    assert plugin.lent_argv("q", "normal")[0] == str(plugin.DEFAULT_LENT_CLI)


def test_a_key_with_no_endpoint_is_refused_and_goes_nowhere(monkeypatch):
    monkeypatch.setenv(synth.API_KEY_ENV, KEY)
    monkeypatch.setenv(synth.PROXY_ENV, "")
    sent = []
    monkeypatch.setattr(synth.urllib.request, "urlopen", lambda *a, **k: sent.append(a))
    with pytest.raises(synth.SynthError, match="no endpoint") as err:
        synth.proxy_chat([{"role": "user", "content": "hi"}])
    assert KEY not in str(err.value)
    assert sent == []
