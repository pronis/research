"""Per-host pacing used by both search and fetch — no network involved here."""

from __future__ import annotations

import time

from pronis_research.polite import RateLimiter


def test_first_call_never_waits():
    limiter = RateLimiter(1.0)
    start = time.monotonic()
    limiter.wait("host")
    assert time.monotonic() - start < 0.05


def test_second_call_same_key_is_paced():
    limiter = RateLimiter(0.3)
    limiter.wait("host")
    start = time.monotonic()
    limiter.wait("host")
    assert time.monotonic() - start >= 0.25


def test_different_keys_do_not_block_each_other():
    limiter = RateLimiter(1.0)
    limiter.wait("a")
    start = time.monotonic()
    limiter.wait("b")
    assert time.monotonic() - start < 0.05
