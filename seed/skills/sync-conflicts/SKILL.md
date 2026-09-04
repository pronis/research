---
name: sync-conflicts
description: Resolve Syncthing conflict files across the two synced roots (~/.claude, ~/.levain) — classify
  each one, merge text into the original, archive the copy, and stop for anything a rule cannot decide.
  Use when the SessionStart hook reports "SYNCTHING CONFLICTS", or the user says "fix the conflicts",
  "resolve sync conflicts", "/sync-conflicts". Not for git merge conflicts (use resolving-merge-conflicts).
required_capabilities:
- filesystem:write
---

# Syncthing conflicts

A conflict copy is the LOSER of an mtime race, **not** necessarily the stale side. It usually
holds edits made on the other box that never arrived here, because the boxes were apart while
both were edited. Deleting it silently drops those edits, and nothing will ever report it.

`resolve.sh` owns finding and classifying. You own the merges it refuses to guess at.

## Run it

```bash
~/.claude/skills/sync-conflicts/resolve.sh            # classify + plan, changes nothing
~/.claude/skills/sync-conflicts/resolve.sh --apply    # do the safe cases only
```

Exit 0 = everything resolved or resolvable mechanically. Exit 1 = at least one needs you.

## What to do per class

| Class | Action |
|---|---|
| `identical` | Byte-identical. `--apply` archives the copy. Nothing to decide. |
| `junk` | Regenerable (logs, `-shm`, caches, and a `-wal` with no frames). `--apply` archives it. Then add an ignore entry — see below. |
| `sqlite-wal` | A `-wal` holding frames past its 32-byte header: committed transactions absent from the `.db`. **Never archive as junk.** See below. |
| `missing-original` | The winning box deleted the file. **Read the copy before dropping it** — that deletion may have been the accident. |
| `binary` | SQLite, images, anything non-text. **Never merge — it corrupts.** Show the user both sizes and mtimes and let them pick. This is not your call. |
| `text` | Read the full diff, not just the `+` lines the script prints. Merge what the original lacks **into the original**. Never overwrite the original wholesale — it won for a reason. Then archive the copy. |

Archive, never `rm`: `~/.claude/backups/sync-conflicts/<date>/` preserving the relative path.
`--apply` does this for you.

## Merging text

There is no common ancestor, so `diff3` and `git merge-file` do not apply and there is no safe
automatic 3-way merge. The `+` lines the script prints are a **candidate**, not an answer —
a reordered line or a changed value shows up there identically to a genuine addition. Read
`diff -u <original> <conflict>` before editing.

Preserve both sides' intent. If the two sides made incompatible edits to the same setting,
stop and ask — do not pick one.

## Stopping the recurrence

After resolving regenerable junk, add the **original's** name so it stops conflicting.
Ignore entries are globs: `daemon` does not match `daemon.log`, `daemon*` does.

Two roots, two different files — this trips people up:

- **`~/.claude`** → edit `~/.claude/.stignore-shared`. It syncs, so one edit covers both boxes
  (`~/.claude/.stignore` is just `#include .stignore-shared`).
- **`~/.levain`** → edit `~/.levain/.stignore` **on both boxes**. It has no `#include`, and
  `.stignore` itself never syncs, so an edit here reaches one box only.

## Note on the anneal store

`~/.levain/.levain/memory.db` is a live SQLite database synced as files. `memory.db-wal` holds
every commit made since the last checkpoint — with a 200KB store and the default 1000-page
autocheckpoint, that is potentially an entire session's writes. Conflicts here are a symptom,
not the disease: Syncthing cannot merge two divergent SQLite files, so a `.db` conflict means
real episodes are sitting in the losing copy. Surface it, never resolve it by picking a winner
silently.

This is not theoretical. On **2026-08-10** a `memory.sync-conflict-…db-wal` of 131872 bytes
(32 frames × 4096) classified as `junk` under the old blanket `*-wal` rule. It held 5 episodes
recorded on the other box at 13:48–13:49Z that existed in no `.db` on either machine; archiving
it as regenerable would have been silent, permanent loss. `is_junk` now splits a `-wal` on
whether it holds frames, and `--selftest` guards both sides.

Recovering one:

1. **Never** apply a `-wal` to a `.db` that has been written since. Proved on a copy that day:
   simulate a later write, replay the WAL, and `PRAGMA integrity_check` returns
   `Tree 2 page 2 cell 0: 2nd reference to page 64` **while still reporting the recovered rows**.
   It reads as success and is corrupt. Snapshot the matching `.db` beside the WAL the moment you
   find one, so the pair survives whatever the live store does next.
2. Rehearse on copies in a scratch dir: `cp` the `.db`, rename the WAL copy to `<db>-wal`, open it,
   and compare `integrity_check` plus row counts against the `.db` alone.
3. Apply for real only with **every writer stopped** — `pkill -f anneal-memory` kills the shell
   running it too if that shell's own command line contains the pattern, so check survivors with
   `ps` rather than trusting the exit code. Opening the store while `serve` runs is the failure
   mode the root `CLAUDE.md` warns about.
4. Verify after: `integrity_check` + `quick_check` + `foreign_key_check` clean, the new row count,
   and that **zero** rows from the pre-recovery `.db` went missing (`attach` the backup and diff
   the id sets). The WAL file disappears on close once checkpointed — that is the success signal.
