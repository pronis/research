---
name: verify-before-claim
description: Turn any statement about what happened — a fix worked, a test passed, a page renders, a
  service is down — into a claim backed by evidence you produced in this session. Use before reporting
  a result, writing a memory note, or closing a task. Not for deciding what to build (use grilling) or
  for reviewing code (use writing-code).
tags:
- verification
- reporting
- evidence
metadata:
  source: derived from the owner's standing rules — record no prediction as a result
---

# Verify before claim

A prediction written as a result is re-read as settled fact every session after.
The cost of being wrong is paid later, by someone who cannot tell.

## The rule

Say only what you watched happen. Everything else is marked:

- `fix applied, effect unverified` — never `fix applied, banner gone`.
- A prediction that must be recorded is stamped `PREDICTED, unverified (<date>)`.
- Two dead theories, or the same symptom twice → stop theorising and go read the
  source, the log, or the service's own request log.

## What counts as evidence, by claim

| Claim | Evidence |
|---|---|
| It renders / it looks right | a screenshot you opened, not a green typecheck — a blank element passes lint |
| The test passes | the runner's output, run here; a test that **skipped** did not pass |
| The service is down | its own log or `ss -ltnp`; a sandboxed `curl` returning `000` proves nothing |
| A file says X | the file re-read now, not a remembered snapshot |
| A peer's change broke it | the same probe run a second way, before naming anyone |
| The library works like this | the current docs, not recall — training data lags |

## Before you close

State plainly what you verified and how. Anything you could not verify is named
as unverified in the same breath — that sentence is the deliverable, not a
weakness in it.

## Self-check

Read your own closing message and underline every factual claim. Each one either
points at output in this session, or is marked unverified. No third category.
