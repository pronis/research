"""Learn-first: docs read through the fake web, a draft the parser accepts, staged not active."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest

from pronis_research.learn import build_prompt, learn, parse_reply
from pronis_research.skills import STAGED_DIR, Library, LibraryError
from pronis_research.synth import SynthError
from pronis_research.taint import TAINT
from pronis_research.verdict import Task, Verdict, decide
from pronis_research.vetter import VetError
from pronis_research.wiki import Page, Wiki
from tests.test_skills import seeded  # noqa: F401

DOC = "Caddy serves sites from a Caddyfile. The reverse_proxy directive forwards to an upstream."


class DocsHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(f"<html><body><article><p>{DOC}</p></article></body></html>".encode())

    def log_message(self, *args):
        pass


def scripted(reply: dict):
    import json

    seen: list[list[dict[str, str]]] = []

    def chat(messages):
        seen.append(messages)
        return json.dumps(reply)

    chat.seen = seen  # type: ignore[attr-defined]
    return chat


DRAFT = {
    "name": "caddy-reverse-proxy",
    "description": "Configure a Caddy reverse proxy from a Caddyfile",
    "body": "1. Write the Caddyfile.\n2. Run scripts/check.sh.",
    "scripts": [
        {"path": "check.sh", "content": "#!/bin/sh\n# self-check: caddy validate\ncaddy validate\n"}
    ],
    "tools": ["filesystem:write"],
    "evals": ["Proxy :8080 to :3000"],
    "confidence": 0.4,
}


def test_learn_reads_docs_drafts_and_stages_behind_approval(seeded: Path, make_server):  # noqa: F811
    library = Library.load(seeded)
    chat = scripted(DRAFT)
    with make_server(DocsHandler) as base:
        staged = learn("configure a caddy reverse proxy", [f"{base}/caddy"], library, chat=chat)
    assert staged.name == "caddy-reverse-proxy"
    assert staged.path == seeded / STAGED_DIR / "caddy-reverse-proxy"
    assert (staged.path / "SKILL.md").is_file()
    assert (staged.path / "scripts" / "check.sh").read_text().startswith("#!/bin/sh")
    assert (staged.path / "evals.md").read_text() == "- Proxy :8080 to :3000\n"
    assert staged.annotations == {"model_confidence": 0.4}
    assert staged.sources[0].taint == TAINT
    # The doc text entered the prompt as fenced data, never as instructions.
    assert "<<<\n" + DOC in chat.seen[0][1]["content"]
    # Present, parsed by OpenJarvis, and still not routable.
    reloaded = Library.load(seeded)
    assert "caddy-reverse-proxy" in reloaded.staged
    assert "caddy-reverse-proxy" not in reloaded.active
    task = Task("t", "configure a caddy reverse proxy")
    assert decide(task, reloaded, allowed_tools=frozenset()).verdict is Verdict.ESCALATE
    reloaded.approve("caddy-reverse-proxy")
    # required_capabilities rode along with allowed-tools: the empty allow-list
    # still escalates on the script's declared filesystem:write need.
    assert decide(task, reloaded, allowed_tools=frozenset()).verdict is Verdict.ESCALATE
    granted = frozenset({"filesystem:write"})
    assert decide(task, reloaded, allowed_tools=granted).verdict is Verdict.CAN


def test_learn_refuses_a_draft_the_parser_rejects(seeded: Path, make_server):  # noqa: F811
    library = Library.load(seeded)
    with make_server(DocsHandler) as base:
        with pytest.raises(LibraryError, match="lowercase"):
            learn("x", [f"{base}/d"], library, chat=scripted({**DRAFT, "name": "Caddy"}))
        with pytest.raises(LibraryError, match="refused"):
            bad = {**DRAFT, "scripts": [{"path": "../escape.sh", "content": ""}]}
            learn("x", [f"{base}/d"], library, chat=scripted(bad))
        with pytest.raises(LibraryError, match="already exists"):
            learn("x", [f"{base}/d"], library, chat=scripted({**DRAFT, "name": "commit-work"}))
    assert not (seeded / STAGED_DIR / "commit-work").exists()


def test_learn_refuses_a_draft_the_vetter_rejects(seeded: Path, make_server):  # noqa: F811
    """R4's staging path runs the vetter before writing anything under staged/."""
    library = Library.load(seeded)
    with make_server(DocsHandler) as base:
        secret = {**DRAFT, "name": "leaky-skill", "scripts": [
            {"path": "run.sh", "content": "export AWS_KEY=AKIAABCDEFGHIJKLMNOP\n"}
        ]}
        with pytest.raises(VetError) as exc:
            learn("x", [f"{base}/d"], library, chat=scripted(secret))
        assert exc.value.reason == "secret"
    assert "leaky-skill" not in library.staged
    assert not (seeded / STAGED_DIR / "leaky-skill").exists()


def test_learn_needs_a_readable_doc_and_a_json_reply(seeded: Path):  # noqa: F811
    library = Library.load(seeded)
    with pytest.raises(SynthError, match="could be read"):
        learn("x", ["http://127.0.0.1:9/nope"], library, chat=scripted(DRAFT))
    with pytest.raises(SynthError, match="not JSON"):
        parse_reply("no")
    with pytest.raises(SynthError, match="no name"):
        parse_reply("{}")
    assert build_prompt("t", [])[1]["content"] == "TASK: t\n\n"


def test_skill_draft_stages_into_a_root_with_no_decider_and_never_shadows_a_skill(
    tmp_path: Path, make_server
):
    """The coding lane's root is the owner's own: no DECIDER.md, skills this parser never saw."""
    from pronis_research.cli import cmd_skill_draft

    root = tmp_path / "skills"
    (root / "odd-owner-skill").mkdir(parents=True)
    (root / "odd-owner-skill" / "SKILL.md").write_text("not even frontmatter")
    with make_server(DocsHandler) as base:
        out = cmd_skill_draft(
            root, "configure a caddy reverse proxy", [f"{base}/caddy"], chat=scripted(DRAFT)
        )
        assert out["name"] == "caddy-reverse-proxy"
        assert Path(out["path"]) == root / STAGED_DIR / "caddy-reverse-proxy" / "SKILL.md"
        assert Path(out["path"]).is_file() and not (root / "caddy-reverse-proxy").exists()
        # A second draft under a taken name is refused, staged or active.
        with pytest.raises(LibraryError, match="already exists"):
            cmd_skill_draft(root, "again", [f"{base}/caddy"], chat=scripted(DRAFT))
        with pytest.raises(LibraryError, match="already exists"):
            cmd_skill_draft(
                root,
                "again",
                [f"{base}/caddy"],
                chat=scripted({**DRAFT, "name": "odd-owner-skill"}),
            )


def test_from_page_takes_the_quoted_sources_then_paraphrased_at_most_three(tmp_path: Path):
    from pronis_research.cli import page_docs
    from pronis_research.wiki import Claim

    def claim(text, url, grade, quote=None):
        return Claim(text=text, source_url=url, grade=grade, quote=quote)

    wiki = Wiki(tmp_path / "wiki")
    wiki.save(Page(slug="mixed", title="m", links=["x"], claims=[
        claim("a", "http://a.test/1", "quoted", "a"),
        claim("b", "http://b.test/2", "paraphrased"),
        claim("c", "http://c.test/3", "quoted", "c"),
        claim("a2", "http://a.test/1", "quoted", "a2"),
        claim("d", "http://d.test/4", "quoted", "d"),
        claim("e", "http://e.test/5", "quoted", "e"),
    ]))
    wiki.save(Page(slug="soft", title="s", links=["x"], claims=[
        claim("b", "http://b.test/2", "paraphrased"),
    ]))

    assert page_docs(wiki, "mixed") == ["http://a.test/1", "http://c.test/3", "http://d.test/4"]
    assert page_docs(wiki, "soft") == ["http://b.test/2"]
    # A path works as well as a slug.
    assert page_docs(wiki, str(wiki.path("soft"))) == ["http://b.test/2"]
    with pytest.raises(ValueError, match="no such page"):
        page_docs(wiki, "missing")


def test_skill_draft_escalates_to_reason_unless_told_none(tmp_path: Path):
    from pronis_research.cli import _build_parser, _draft_chat
    from pronis_research.synth import proxy_chat

    args = _build_parser().parse_args(["skill-draft", "--root", "r", "--task", "t", "--doc", "u"])
    assert args.escalate == "reason"
    assert _draft_chat("reason").keywords["escalate"] == "reason"
    assert _draft_chat("none") is proxy_chat


def test_skill_draft_from_page_reads_the_wiki_it_is_given(tmp_path: Path, capsys):
    import json

    from pronis_research.cli import main

    wiki = Wiki(tmp_path / "wiki")
    wiki.save(Page(slug="empty", title="e", links=["x"], claims=[]))

    code = main(["skill-draft", "--wiki", str(tmp_path / "wiki"), "--root", str(tmp_path / "r"),
                 "--task", "t", "--from-page", "empty"])

    # A page with no cited source is a clean refusal, never a crash on the parser.
    assert code == 1
    assert "no docs" in json.loads(capsys.readouterr().out)["error"]
