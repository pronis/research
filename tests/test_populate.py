"""S3.5: the loop over `learn` for every skill-shaped, accepted plan item."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from pronis_research.scientist import populate as pop
from pronis_research.scientist.plan import PROVENANCE_EXTERNAL, PlanItem
from pronis_research.skills import Library
from pronis_research.taint import TAINT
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


def skill_item(name: str, url: str, **over) -> PlanItem:
    fields = {
        "id": f"skill:{name}",
        "kind": "skill",
        "name": name,
        "does": f"drafts a {name} skill from its vendor docs",
        "why_this_user": "because",
        "evidence": (f"source={url} ({TAINT})",),
        "install": "let learn-first draft it from the docs",
        "undo": "delete the staged skill directory",
        "provenance": PROVENANCE_EXTERNAL,
    }
    fields.update(over)
    return PlanItem(**fields)


def scripted_by_task(drafts: dict[str, dict]):
    seen: list[list[dict[str, str]]] = []

    def chat(messages):
        seen.append(messages)
        content = messages[1]["content"]
        for task, draft in drafts.items():
            if content.startswith(f"TASK: {task}"):
                return json.dumps(draft)
        raise AssertionError(f"unscripted task in {content!r}")

    chat.seen = seen  # type: ignore[attr-defined]
    return chat


def draft(name: str) -> dict:
    return {
        "name": name,
        "description": f"Use {name}",
        "body": "1. Do the thing.",
        "scripts": [],
        "evals": [f"Use {name}"],
        "confidence": 0.5,
    }


def test_populate_stages_two_skills_from_a_two_item_plan(seeded: Path, make_server):  # noqa: F811
    library = Library.load(seeded)
    with make_server(DocsHandler) as base:
        items = [
            skill_item("caddy-reverse-proxy", f"{base}/caddy"),
            skill_item("nginx-reverse-proxy", f"{base}/nginx"),
        ]
        chat = scripted_by_task(
            {
                "caddy-reverse-proxy": draft("caddy-reverse-proxy"),
                "nginx-reverse-proxy": draft("nginx-reverse-proxy"),
            }
        )
        report = pop.populate(items, library, chat=chat)

    assert {s.name for s in report.staged} == {"caddy-reverse-proxy", "nginx-reverse-proxy"}
    assert report.already_present == []
    assert report.failed == []
    reloaded = Library.load(seeded)
    assert {"caddy-reverse-proxy", "nginx-reverse-proxy"} <= reloaded.staged.keys()


def test_an_already_existing_name_is_reported_not_raised_and_the_run_continues(
    seeded: Path, make_server  # noqa: F811
):
    library = Library.load(seeded)
    with make_server(DocsHandler) as base:
        items = [
            # "commit-work" is already active in the seeded library.
            skill_item("commit-work", f"{base}/one"),
            skill_item("caddy-reverse-proxy", f"{base}/two"),
        ]
        chat = scripted_by_task(
            {
                "commit-work": draft("commit-work"),
                "caddy-reverse-proxy": draft("caddy-reverse-proxy"),
            }
        )
        report = pop.populate(items, library, chat=chat)

    assert report.already_present == ["commit-work"]
    assert [s.name for s in report.staged] == ["caddy-reverse-proxy"]
    assert report.failed == []


def test_an_item_whose_docs_all_fail_is_reported_with_its_urls(seeded: Path):  # noqa: F811
    library = Library.load(seeded)
    bad_url = "http://127.0.0.1:9/nope"
    items = [skill_item("unreachable-tool", bad_url)]

    report = pop.populate(items, library, chat=scripted_by_task({"unreachable-tool": draft("x")}))

    assert report.staged == []
    assert report.already_present == []
    (failure,) = report.failed
    assert failure["name"] == "unreachable-tool"
    assert failure["docs"] == [bad_url]
    assert "could be read" in failure["reason"]


def test_the_per_run_cap_holds(seeded: Path, make_server):  # noqa: F811
    library = Library.load(seeded)
    with make_server(DocsHandler) as base:
        items = [skill_item(f"tool-{n}", f"{base}/{n}") for n in range(4)]
        chat = scripted_by_task({f"tool-{n}": draft(f"tool-{n}") for n in range(4)})

        report = pop.populate(items, library, chat=chat, cap=2)

    assert len(report.staged) == 2
    assert len(chat.seen) == 2


def test_resolve_docs_reads_the_source_urls_out_of_evidence():
    item = skill_item("x", "https://example.invalid/docs")
    assert pop.resolve_docs(item) == ["https://example.invalid/docs"]

    owner_item = PlanItem(
        id="skill:y",
        kind="skill",
        name="y",
        does="d",
        why_this_user="w",
        evidence=("repos_in_language=1/1 (Python)",),
        install="i",
        undo="u",
        provenance="owner_decision",
    )
    assert pop.resolve_docs(owner_item) == []
