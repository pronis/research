"""Rank search results exactly as a run does, with the model call left to whoever asks.

The core repository measures how well a model ranks search results, in its
`machine/bench/ranking_battery.py`, and must not import this package, so this script lends it
the real prompt and the real reading of the reply. One JSON object a line on stdin and stdout,
any number of cases one after the other:

    in   {"question": "...", "results": [{"title": "...", "url": "...", "snippet": "..."}, ...]}
    out  {"messages": [...]}            what to send the model
    in   {"reply": "..."}               what it answered
    out  {"ranked": [3, 1]}             places in `results`, from 1, best first
      or {"unread": "why"}              a run would keep the search order

Run it with this repository's own interpreter: `.venv/bin/python scripts/rank_case.py`.
"""

from __future__ import annotations

import json
import sys

from research.search import SearchResult
from research.synth import SynthError, rank_results


def say(value: dict) -> None:
    print(json.dumps(value), flush=True)


def ask(messages: list[dict[str, str]]) -> str:
    say({"messages": messages})
    return json.loads(sys.stdin.readline())["reply"]


def main() -> None:
    for line in iter(sys.stdin.readline, ""):
        case = json.loads(line)
        results = [SearchResult(**r) for r in case["results"]]
        places = {id(r): n for n, r in enumerate(results, start=1)}
        try:
            ranked = rank_results(case["question"], results, ask)
            say({"ranked": [places[id(r)] for r, _ in ranked]})
        except SynthError as exc:
            say({"unread": str(exc)})


if __name__ == "__main__":
    main()
