"""Two gates every drafted or imported skill passes before staging.

Shape follows LobsterAI's vetter plus Spec 5's context-economy rule: static
checks first (secrets, curl-pipe-bash, tools a script uses but the skill
never declared, a script with no self-check), then a size lint (prose within
a token budget taken from a config default). Each rejects with a named
reason — never a bare bool — because the "why" is what the owner (or a test)
needs to act on. The size lint is the one function: R4 (skills) and R2 (wiki
pages, ``wiki.lint``) call the same ``size_violation``, never two readings of
the same rule.
"""

from __future__ import annotations

import re

from .skills import (
    KNOWN_FRONTMATTER_FIELDS,
    MAX_LIST_FIELD_ITEMS,
    SKILL_TOKEN_BUDGET,
    LibraryError,
    approx_tokens,
    split_frontmatter,
)

_SECRET_PATTERNS = {
    "aws-access-key": re.compile(r"AKIA[0-9A-Z]{16}"),
    "private-key-block": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "github-token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    "slack-token": re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    "assigned-secret": re.compile(
        r"(?i)\b(api[_-]?key|secret|token|password)\b\s*[:=]\s*['\"][A-Za-z0-9/+_.-]{12,}['\"]"
    ),
}
# curl/wget straight into a shell — the install step LobsterAI's vetter refuses outright.
_CURL_PIPE_BASH = re.compile(r"(?i)\b(curl|wget)\b[^\n|]*\|\s*(sudo\s+)?(sh|bash|zsh)\b")
# A script "carries a self-check" when it names the check, mechanically: a marker
# comment, not a claim inferred from reading the rest of the script.
_SELF_CHECK = re.compile(r"(?im)^\s*(#|//)\s*self-check:")
_TOOL_MARKERS: dict[str, re.Pattern[str]] = {
    "network:fetch": re.compile(
        r"(?i)\b(curl|wget)\b|requests\.(get|post)|urllib\.request|fetch\("
    ),
    "filesystem:write": re.compile(
        r"(?i)\brm\s+-rf\b|\bmv\s+\S|\bcp\s+\S|>>?\s*\S|open\([^)]*['\"]w"
    ),
}


class VetError(LibraryError):
    """A drafted or imported skill fails a gate. ``reason`` names the violation class."""

    def __init__(self, reason: str, detail: str) -> None:
        self.reason = reason
        self.detail = detail
        super().__init__(f"{reason}: {detail}")


def size_violation(raw: str, *, budget: int, label: str = "") -> str | None:
    """The one size lint: ``None`` within budget, else the exact overage.

    Callable on a SKILL.md's raw text (R4) or a rendered wiki page (R2) —
    both are prose measured the same way against a config-default budget.
    """
    n = approx_tokens(raw)
    if n <= budget:
        return None
    prefix = f"{label} " if label else ""
    return f"{prefix}~{n} tokens, budget {budget}, over by {n - budget}"


def _declared_tools(front: dict) -> set[str]:
    declared = set(front.get("allowed-tools") or ())
    declared |= set(front.get("required_capabilities") or ())
    meta = (front.get("metadata") or {}).get("openjarvis") or {}
    declared |= set(meta.get("required_capabilities") or ())
    return declared


def vet_frontmatter(raw: str) -> None:
    """The schema gate: only recognized fields, and no list past its budget.

    Recognized = the agentskills.io base + OpenJarvis's own FIELD_MAPPING +
    the field-survey P2 extras (``triggers``, ``allowed_tools``) — the same
    set the R4 parse now types (``skills.KNOWN_FRONTMATTER_FIELDS``), so a
    field this gate accepts is one the parse can also read back typed.
    """
    front, _ = split_frontmatter(raw)
    unknown = set(front) - KNOWN_FRONTMATTER_FIELDS
    if unknown:
        raise VetError("unknown-field", f"{sorted(unknown)} not in the recognized SKILL.md schema")
    for name, value in front.items():
        if isinstance(value, list) and len(value) > MAX_LIST_FIELD_ITEMS:
            raise VetError(
                "oversize-list",
                f"{name!r} has {len(value)} items, budget {MAX_LIST_FIELD_ITEMS}",
            )


def vet_static(raw: str, scripts: dict[str, str]) -> None:
    """Frontmatter schema, secrets, curl-pipe-bash, undeclared tools, missing self-checks.

    Raises on the first violation found, named by ``reason``.
    """
    vet_frontmatter(raw)
    front, _ = split_frontmatter(raw)
    for path, text in {"SKILL.md": raw, **scripts}.items():
        for name, pattern in _SECRET_PATTERNS.items():
            if pattern.search(text):
                raise VetError("secret", f"{path} matches {name}")
        if _CURL_PIPE_BASH.search(text):
            raise VetError("curl-pipe-bash", path)
    declared = _declared_tools(front)
    for path, text in scripts.items():
        for tool, pattern in _TOOL_MARKERS.items():
            if pattern.search(text) and tool not in declared:
                raise VetError("undeclared-tool", f"{path} needs {tool!r}, not in allowed-tools")
        if not _SELF_CHECK.search(text):
            raise VetError("no-self-check", f"{path} carries no '# self-check:' marker")


def vet_size(raw: str, *, budget: int = SKILL_TOKEN_BUDGET, label: str = "skill") -> None:
    violation = size_violation(raw, budget=budget, label=label)
    if violation is not None:
        raise VetError("oversize", violation)


def vet(raw: str, scripts: dict[str, str], *, budget: int = SKILL_TOKEN_BUDGET) -> None:
    """Both gates, in order: static (cheap, decisive) before size."""
    vet_static(raw, scripts)
    vet_size(raw, budget=budget)
