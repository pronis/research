"""The fence over hai-research's own two web requests.

The search query is redacted before it leaves; a URL carrying a secret is refused
rather than rewritten. The last test is the one that matters over time: the pattern
set is a copy of hai-context's, and this fails when the copies drift.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import pronis_research.fence as fence
from pronis_research.fence import url_leaks
from pronis_research.fetch import FetchError, fetch_page
from pronis_research.polite import RateLimiter
from pronis_research.search import web_search

SECRET = "sk-ant-api03-AAAAAAAAAAAAAAAAAAAAAAAA"
PII = "owner@example.test"

HAI_CONTEXT_EGRESS = (
    Path(__file__).resolve().parents[2] / "hai-context/src/hai_context/egress.py"
)


def _patterns_source(path: Path) -> str:
    for node in ast.parse(path.read_text()).body:
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") == "PATTERNS":
            return ast.unparse(node.value)
    raise AssertionError(f"no PATTERNS assignment in {path}")


def test_search_query_does_not_leave_with_a_secret_or_pii_in_it():
    sent = []

    def backend(query, *, max_results, timeout):
        sent.append(query)
        return []

    web_search(
        f"what is {SECRET} and who is {PII}",
        limiter=RateLimiter(0),
        search_fn=backend,
    )
    (query,) = sent
    assert SECRET not in query
    assert PII not in query
    assert "[redacted:anthropic-key]" in query
    assert "[redacted:email]" in query


def test_fetch_refuses_a_url_carrying_a_secret_without_echoing_it():
    with pytest.raises(FetchError) as exc:
        fetch_page(f"http://example.test/x?token={SECRET}&who={PII}", limiter=RateLimiter(0))
    assert SECRET not in str(exc.value)
    assert PII not in str(exc.value)
    assert "anthropic-key" in str(exc.value)


def test_a_plain_url_with_a_millisecond_timestamp_still_fetches():
    # The card-number carve-out in fence.py: 13 digits is also every cache-buster.
    assert url_leaks("http://example.test/article?t=1725792000000") == ()


def test_pattern_set_has_not_drifted_from_hai_context():
    """hai_context.egress is the source of truth; this copy must match it exactly.

    Compared as source, not imported: importing the package pulls in hai-context's
    whole dependency set, which is exactly the cross-lane coupling RULES.md forbids.
    """
    if not HAI_CONTEXT_EGRESS.exists():
        pytest.skip("hai-context is not a sibling checkout here")
    assert _patterns_source(HAI_CONTEXT_EGRESS) == _patterns_source(Path(fence.__file__))
