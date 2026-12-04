"""BM25-only calibration of the evidence selection's floor and strong bar (no model call).

Run: .venv/bin/python scripts/calibrate_selection.py. Scores the HAI OS code and docs roots;
the private vault is not scored. Last run 2026-10-31 set LOCAL_FLOOR 2.0, LOCAL_STRONG 18.0.
"""
from pronis_research.local import best_local_score

Q = [
 ("in", "how does the guest door check identity"),
 ("in", "where is the cockpit layout stored"),
 ("in", "how does git_sync decide to restart a unit"),
 ("in", "what does the hai-context proxy do with a request over the token cap"),
 ("in", "how does the research tool pick its sources"),
 ("in", "which port does the gateway listen on"),
 ("out", "latest llama.cpp Vulkan release"),
 ("out", "EU AI act obligations for NGOs"),
 ("out", "which foundations fund digital education projects in Belgium"),
 ("out", "which vector database library should we choose for a small search feature"),
 ("out", "what does the GDPR say about storing student data"),
 ("out", "how to prepare a marathon with a knee injury"),
 ("out", "three day itinerary for Lisbon with a toddler"),
 ("out", "what is the research of Yoshua Bengio about"),
 ("out", "how does a Solid pod handle access control"),
 ("out", "how does the Matrix protocol encrypt rooms"),
 ("out", "what is a good structure for a grant application to Horizon Europe"),
 ("out", "how does the Linux kernel schedule processes"),
 ("out", "how to set up a tailscale subnet router"),
 ("out", "what are the side effects of magnesium supplements"),
 ("out", "how does the Belgian tax system treat freelancers"),
 ("out", "how do language models handle long context"),
]
for kind, question in Q:
    scores = " ".join(f"{p}={best_local_score(p, question):.1f}" for p in ("code", "docs"))
    print(kind, "|", question, "|", scores, flush=True)
