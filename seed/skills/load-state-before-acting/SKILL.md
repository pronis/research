---
name: load-state-before-acting
description: Read the current state from disk and live output before acting on it — files, running
  processes, git, other sessions — instead of acting on what you remember or were told. Use at the
  start of a task, after any pause, and whenever something is not where you expected. Not for finding
  which file to read (use graphify or find-skills).
tags:
- state
- git
- sessions
metadata:
  source: derived from the owner's standing rules — disk and live output beat memory
---

# Load state before acting

Memory is a stale snapshot. Ground truth is the file as it is now, the process as
it is now, the branch as it is now. When they disagree, ground truth wins — and
the disagreement is said out loud, never resolved quietly.

## Before acting

1. **Re-read the file.** A remembered path, function or flag is verified to still
   exist before it is recommended or edited.
2. **Ask the machine, not the memory.** `git log`, `git status`, the process list,
   the service's own log. A lookup you could run is never handed back to the owner.
3. **Identify a package exactly** before installing or judging it: `which -a`, the
   global root, existing installs. A name match is not the package.
4. **A reference you were given is load-bearing** — the method, the gist, the
   folder. Read the source before designing; it usually contains the answer
   already shaped.

## Unplanned state means another session, not a mystery

Work you did not write, a moved HEAD, a file changed under you: list the live
sessions and read their prompts before committing, amending, or force-pushing
over it.

- On a checkout a peer is using, commit with a pathspec — a bare commit swallows
  their staged work. Filter your own hunks into the index when their unfinished
  edits sit in a file you must commit.
- Never discard modifications you did not make. Stash or copy first.
- A file read out of a checkout being written can be truncated mid-write. Re-read
  before calling it broken.

## Self-check

Every fact your plan rests on came from a command run in this session, and you can
name which one.
