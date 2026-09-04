---
name: skill-judge
description: Evaluate Agent Skill design quality against official specifications and best practices. Use
  when reviewing, auditing, or improving SKILL.md files and skill packages. Provides multi-dimensional
  scoring and actionable improvement suggestions. Not for reviewing ordinary code (use /code-review) or
  finding new skills to install (use find-skills).
---

# skill-judge

Evaluate a SKILL.md or a skill package against the agentskills.io spec and the
patterns taken from the official examples. Score, then say what to change.

## The formula everything else serves

> Good skill = expert-only knowledge − what the model already knows.

A skill is a knowledge externalization mechanism, not a tutorial. Explaining what
the model already knows is token waste, and the context window is shared with the
system prompt, the conversation, and every other loaded skill.

## Protocol

1. **Knowledge-delta scan** — first pass, whole file: what here could the model not
   have produced itself? Little or nothing → the score is capped, whatever else is good.
2. **Structure** — is the SKILL.md thin with the depth in referenced files, and is
   every referenced file reachable and actually referenced?
3. **Score the eight dimensions** out of 120: knowledge delta (20), mindset and
   procedures (15), anti-patterns (15), spec compliance, description above all (15),
   progressive disclosure (15), freedom calibration (15), pattern recognition (10),
   practical usability (15).
4. **Total, grade, report** — summary, the per-dimension table, critical issues,
   and the top three improvements stated as edits.

## Never

Never score from the description alone, never reward length, never treat a
well-formatted dump as disclosure, and never pass a skill whose triggers do not say
when *not* to use it.

`reference.md` carries the per-dimension rubrics, the nine failure patterns (the
Tutorial, the Dump, the Orphan References, the Checkbox Procedure, the Vague
Warning, the Invisible Skill, the Wrong Location, the Over-Engineered, the Freedom
Mismatch), the report template and the quick checklist.

## Self-check

Judge this skill with itself: the score it gives its own SKILL.md is one you can
defend line by line.
