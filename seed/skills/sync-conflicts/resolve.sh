#!/usr/bin/env bash
# self-check: resolve.sh --selftest
# Syncthing conflict triage for the two synced roots (~/.claude, ~/.levain).
#
# Single source of truth for FINDING and CLASSIFYING conflicts. The SessionStart
# hook (hooks/sync-conflicts.sh) and the sync-conflicts skill both read from here
# so the rules live in one place instead of two that drift apart.
#
#   resolve.sh --list      one path per line, nothing else (what the hook needs)
#   resolve.sh             classify every conflict, print a plan, change nothing
#   resolve.sh --apply     do the mechanically safe cases; stop at anything needing judgment
#   resolve.sh --selftest  build a fixture tree, assert the classifier, exit nonzero on failure
#
# What --apply will do on its own: archive an identical duplicate, archive a
# conflict whose original is gone, archive regenerable junk. What it will NEVER
# do: touch a binary/SQLite pair, or merge text. Both need a human or a model
# reading the diff, and a wrong guess there is silent data loss.
set -uo pipefail

ROOTS=("$HOME/.claude" "$HOME/.levain")
ARCHIVE="$HOME/.claude/backups/sync-conflicts/$(date +%Y-%m-%d)"

# Leading dot required: real conflicts are <base>.sync-conflict-<date>-<time>-<id><ext>.
# A bare *sync-conflict* pattern also matches the hook's own filename.
# backups/ is pruned because it sits inside ~/.claude: without this, every file
# this script archives is re-detected as a live conflict on the next run, forever.
find_conflicts() {
  find "${ROOTS[@]}" \
    -path '*/.stversions/*' -prune -o \
    -path "$HOME/.claude/backups/*" -prune -o \
    -name '*.sync-conflict-*' -print 2>/dev/null | sort
}

# Strip the .sync-conflict-<8>-<6>-<deviceID> infix, keeping any extension after it.
original_of() {
  printf '%s\n' "$1" | sed -E 's/\.sync-conflict-[0-9]{8}-[0-9]{6}-[A-Z0-9]+//'
}

# Regenerable = safe to drop without reading. Name-based on purpose: content
# sniffing cannot tell a log from a note, but the filename reliably can here.
# ponytail: name heuristic, not content. Add patterns as new junk conflicts show up.
is_junk() {
  case "${1##*/}" in
    *.log|*.log.*|*-shm|*.tmp|*.cache|*.pyc) return 0 ;;
    *.last-update-result.json|.last-cleanup|*.lock) return 0 ;;
    # A -wal is junk only when it holds no frames. Anything past the 32-byte
    # header is committed data that is NOT in the .db yet: on 2026-08-10 a
    # 131872-byte one carried 5 anneal episodes that existed nowhere else, and
    # the old *-wal rule here would have archived them as regenerable.
    # A -shm above stays junk for real — sqlite rebuilds it from the WAL.
    *-wal) [ "$(stat -c%s "$1" 2>/dev/null || echo 0)" -le 32 ] ;;
    *) return 1 ;;
  esac
}

is_binary() {
  # -I makes grep treat binary as non-matching; '' matches any line of text.
  ! grep -Iq '' "$1" 2>/dev/null
}

# One of: missing-original identical junk sqlite-wal binary text
classify() {
  local conflict="$1" original="$2"
  [ -e "$original" ]            || { echo missing-original; return; }
  cmp -s "$conflict" "$original" && { echo identical;        return; }
  is_junk "$conflict"           && { echo junk;              return; }
  # Reached only by a -wal with frames, since an empty one is junk above.
  case "${conflict##*/}" in *-wal) echo sqlite-wal; return ;; esac
  is_binary "$conflict" || is_binary "$original" && { echo binary; return; }
  echo text
}

archive() {
  local f="$1" rel dest
  rel="${f#"$HOME"/}"
  dest="$ARCHIVE/$rel"
  mkdir -p "$(dirname "$dest")" && mv "$f" "$dest" && echo "    archived -> $dest"
}

stat_line() {
  [ -e "$1" ] && stat -c '%s bytes, mtime %y' "$1" 2>/dev/null || echo "(absent)"
}

case "${1:---report}" in
--list)
  find_conflicts
  exit 0
  ;;

--selftest)
  tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
  suf=".sync-conflict-20260803-180201-DEVICE2"
  fail=0
  check() { # name expected conflict original
    got=$(classify "$3" "$4")
    if [ "$got" = "$2" ]; then echo "ok   $1"; else echo "FAIL $1: want $2, got $got"; fail=1; fi
  }

  printf 'a\n'   > "$tmp/same.md";  printf 'a\n'   > "$tmp/same$suf.md"
  check identical        identical        "$tmp/same$suf.md"    "$tmp/same.md"

  printf 'a\nb\n' > "$tmp/diff.md"; printf 'a\nc\n' > "$tmp/diff$suf.md"
  check text             text             "$tmp/diff$suf.md"    "$tmp/diff.md"

  printf 'x\n' > "$tmp/gone$suf.md"
  check missing-original missing-original "$tmp/gone$suf.md"    "$tmp/gone.md"

  # junk must win over identical-content checks only when content differs
  printf 'old\n' > "$tmp/daemon.log"; printf 'new\n' > "$tmp/daemon$suf.log"
  check junk             junk             "$tmp/daemon$suf.log" "$tmp/daemon.log"

  printf 'A\000B\n' > "$tmp/db.db";  printf 'A\000C\n' > "$tmp/db$suf.db"
  check binary           binary           "$tmp/db$suf.db"      "$tmp/db.db"

  # A -wal splits on whether it holds frames past the 32-byte header. The empty
  # side is the regression guard for the rule that ate 5 episodes on 2026-08-10.
  : > "$tmp/mem.db-wal"; head -c 32 /dev/zero > "$tmp/mem$suf.db-wal"
  check junk             junk             "$tmp/mem$suf.db-wal" "$tmp/mem.db-wal"

  head -c 4128 /dev/zero > "$tmp/full$suf.db-wal"; : > "$tmp/full.db-wal"
  check sqlite-wal       sqlite-wal       "$tmp/full$suf.db-wal" "$tmp/full.db-wal"

  head -c 512 /dev/zero > "$tmp/shm.db-shm"; head -c 256 /dev/zero > "$tmp/shm$suf.db-shm"
  check junk             junk             "$tmp/shm$suf.db-shm" "$tmp/shm.db-shm"

  # the name-mangling half, which is where a space in a folder name would bite
  got=$(original_of "/home/x/Agent Log/note$suf.md")
  if [ "$got" = "/home/x/Agent Log/note.md" ]; then echo "ok   original_of"
  else echo "FAIL original_of: got $got"; fail=1; fi

  exit $fail
  ;;

--apply) APPLY=1 ;;
--report) APPLY=0 ;;
*) echo "usage: resolve.sh [--list|--report|--apply|--selftest]" >&2; exit 2 ;;
esac

mapfile -t conflicts < <(find_conflicts)
[ ${#conflicts[@]} -eq 0 ] && { echo "No Syncthing conflicts."; exit 0; }

needs_judgment=0
for c in "${conflicts[@]}"; do
  o=$(original_of "$c")
  kind=$(classify "$c" "$o")
  echo "[$kind] $c"
  echo "    original: $o"
  echo "    conflict: $(stat_line "$c")"
  echo "    original: $(stat_line "$o")"

  case "$kind" in
  identical)
    echo "    -> byte-identical, nothing to merge. Archive the copy."
    [ "$APPLY" = 1 ] && archive "$c"
    ;;
  junk)
    echo "    -> regenerable. Archive, then add the ORIGINAL's name to ~/.claude/.stignore-shared"
    echo "       (globs: 'daemon' does not match 'daemon.log', 'daemon*' does)."
    [ "$APPLY" = 1 ] && archive "$c"
    ;;
  missing-original)
    echo "    -> original is gone; the winning box deleted it. Read the copy before dropping it."
    needs_judgment=1
    ;;
  sqlite-wal)
    echo "    -> SQLite WAL carrying frames: committed transactions that are NOT in the .db."
    echo "       Never archive this as junk. It is only replayable against the EXACT .db image"
    echo "       it was written from — dropped next to a .db that has moved on, sqlite reports"
    echo "       the new rows and a corrupt b-tree at the same time, so it looks recovered."
    echo "       Recover on copies first: cp the .db and this file to a scratch dir, rename the"
    echo "       copy to <db>-wal, then sqlite3 <db> 'PRAGMA integrity_check;' and compare row"
    echo "       counts against the .db alone. Only apply for real with every writer stopped."
    needs_judgment=1
    ;;
  binary)
    echo "    -> BINARY/SQLite. Do NOT merge, it corrupts. Sizes and mtimes above; the user picks."
    needs_judgment=1
    ;;
  text)
    echo "    -> lines the ORIGINAL is missing (merge candidate, NOT auto-applied):"
    comm -13 <(sort "$o") <(sort "$c") | sed 's/^/       + /'
    echo "    -> full diff: diff -u '$o' '$c'"
    needs_judgment=1
    ;;
  esac
  echo
done

if [ "$needs_judgment" = 1 ]; then
  echo "Some conflicts need a diff read, not a rule. Merge INTO the original — it won the"
  echo "mtime race for a reason — then archive the copy. Never overwrite the original wholesale."
  exit 1
fi
exit 0
