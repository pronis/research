"""The egress fence for the web requests hai-research opens itself.

Model calls from this repo go to the context proxy on :18701, and hai-context
fences them: provenance filter, spend cap, `redact_secrets`, ledger descriptor.
The search query and the page fetch never pass through that proxy, so nothing
fenced them at all — and a query the model composed out of the vault or a
transcript is content, which left this box verbatim. The query reaches ddgs and
the owner's SearXNG (loopback, but it forwards the query to public engines) only
after `redact_outbound`, whichever answers.

`PATTERNS` below is a **copy** of `hai_context.egress.PATTERNS`, which stays the
source of truth: fix or add a pattern there first, then mirror it here. It is
copied rather than imported because RULES.md has lanes integrate over the
contracts at runtime, never over imports across lane dirs, and hai-context
exposes no runtime contract for redacting a string (`/v1/cloud/egress` is a
read-only stream). `tests/test_fence.py` fails when the two copies drift.

This is the redaction half of the fence only. These requests still carry no
spend cap and leave no ledger row: recording one would need a write endpoint
hai-context does not have.
"""

from __future__ import annotations

import re

# Copied verbatim from hai_context/egress.py — ordered, longest shapes first, so a
# key is redacted as a key rather than half-eaten by a looser pattern.
PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "private-key",
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    ),
    ("openrouter-key", re.compile(r"\bsk-or-v1-[A-Za-z0-9_-]{16,}")),
    ("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{16,}")),
    ("openai-key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}")),
    ("github-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("aws-key-id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("bearer-token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{20,}=*")),
    ("card-number", re.compile(r"\b\d(?:[ -]?\d){12,18}\b")),
    ("iban", re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}\b")),
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("phone", re.compile(r"(?<![\w.])\+\d[\d ().-]{7,17}\d(?![\w.])")),
)

# A URL is an address, not content: rewriting it sends a different request, so a
# URL that carries a secret is refused instead of redacted. `card-number` is left
# out of that check — its shape (13-19 digits) is also every millisecond timestamp
# and long numeric id that turns up in a query string, and a false refusal here
# silently drops a source from the pipeline.
# ponytail: whole-pattern exclusion; narrow it (query values only) if a real card
# number in a URL ever becomes a case worth catching.
URL_PATTERNS = tuple((kind, pattern) for kind, pattern in PATTERNS if kind != "card-number")


def redact_outbound(text: str) -> tuple[str, tuple[str, ...]]:
    """The text as it may leave the box, and which kinds were taken out of it."""
    kinds = []
    for kind, pattern in PATTERNS:
        text, count = pattern.subn(f"[redacted:{kind}]", text)
        if count:
            kinds.append(kind)
    return text, tuple(kinds)


def url_leaks(url: str) -> tuple[str, ...]:
    """The secret or PII kinds a URL carries — empty when it is safe to request."""
    return tuple(kind for kind, pattern in URL_PATTERNS if pattern.search(url))
