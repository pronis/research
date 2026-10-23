"""The taint stamped on anything that came off the web.

R3: web content is exactly as attacker-written as email. It is a constant,
never read off a response, so no caller can fetch its way out of it.
"""

TAINT = "EXTERNAL"

LOCAL = "LOCAL"
"""On-box text the owner or his agents wrote (code, docs, vault), not attacker-written web."""
