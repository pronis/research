# Decider

How a task is routed. Read before every dispatch.

## Route

1. Match the task against the active skill library. Staged skills never match.
2. Verdict, on observables only — never on a model's self-report:
   - **can** — top match at or above threshold, its tools within the allow-list,
     the wiki covers the topic.
   - **learn-first** — no match, but the primary docs are reachable. Research them,
     draft the skill, stage it. The owner approves; the loop never activates it.
   - **escalate** — otherwise. Up the model chain first, then to the owner.
3. On `can`: launch one fresh agent carrying this file, exactly one skill, and the
   task. Nothing else.

## Model

From the matched skill: `model:` outright, else `tier:` against the candidate list.
No skill binding → the smallest local model that holds the tools the task needs.
Cloud is the last lane, logged per call, budget-capped, behind the egress fence.

## Mid-run

Re-open the verdict, excluding the failing skill, on any of: N consecutive tool
failures, the same tool call repeated identically, the step budget exceeded.
Counted, never judged.

## Standing

- One skill per agent. A second loaded skill is a routing failure, not a shortcut.
- Confidence — the model's own, anyone's — is logged as an annotation and branched
  on never.
- Repetition plus stability means the answer is a script in the skill's `scripts/`,
  not instructions re-followed. See `shelf/` for what that looks like done.
- A skill's own `## Self-check` is how a run is judged finished.
- Every generated artifact is clarity only, within its token budget.
