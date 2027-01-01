"""scripts/rank_case.py: the pipe the core's ranking test uses, driven as it drives it."""

import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "rank_case.py"
RESULTS = [{"title": f"t{n}", "url": f"https://s{n}.example/", "snippet": "s"} for n in (1, 2, 3)]


def test_two_cases_in_a_row_a_ranking_and_a_reply_that_is_none():
    lines = []
    for reply in ('{"ranked": [{"n": 3, "why": "docs"}, {"n": 1}]}', "the third one"):
        lines += [{"question": "why é?", "results": RESULTS}, {"reply": reply}]
    done = subprocess.run(
        [sys.executable, str(SCRIPT)], input="".join(json.dumps(x) + "\n" for x in lines),
        capture_output=True, text=True, timeout=30, check=True,
    )
    first, ranked, second, unread = [json.loads(x) for x in done.stdout.splitlines()]
    assert "why é?" in first["messages"][1]["content"] and first == second
    assert ranked == {"ranked": [3, 1]}
    assert "not the ranked JSON" in unread["unread"]
