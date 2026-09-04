# propagate

`~/Documents/GitHub/propagate` — a LangGraph workflow plus a systemd service.
Client outreach; archived, not live.

## What it crystallized

Research a product, decide who to talk to, find the companies, find the people,
write to them, follow up on a cadence, and stop when someone replies. Done live,
each step is a fresh prompt and a fresh chance to lose the thread.

The split is the lesson: **a workflow that thinks, and a daemon that acts.**

- `python main.py` runs the phases — product analysis, ICP, company discovery,
  people enrichment (Apollo first, Hunter.io as fallback), draft generation — and
  saves everything under `campaigns/<slug>/`. Every phase persists, so runs are
  resumable, phases skippable, drafts written incrementally as they are produced.
- `service.py` sends: a queue, working-hours enforcement with a grace window,
  sequence intervals, randomized pacing around the configured delay, and
  reply-aware control — a reply pauses the next message until reactivated by hand.

The drafts exist on disk before anything is sent, and later emails in a sequence
are generated only when the sequence reaches them — the pathway does not spend a
model on work the campaign may never need.

## Where AI re-enters

At exactly three points: the research phase, drafting, and regeneration when a
draft is rejected. Delivery, timing, pacing and reply handling are code, because
the failure mode of a model deciding when to send is unbounded.

Judgment stays with the owner where it belongs — the ideal-customer profile is
reviewed and edited before the workflow continues.

## Its self-check

`tests/test_integration_workflow.py` runs the phases end to end, and
`usage_tracker.py` is the other half: per-provider API logs and a campaign-wide
spend summary accumulated into one file. A crystallized pipeline that spends money
needs its own meter, or the first sign of a runaway is the invoice.
