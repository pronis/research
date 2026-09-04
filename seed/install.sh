#!/usr/bin/env bash
# Install the seed library into the skill root the dispatcher loads.
#
# self-check: install.sh --dry-run lists every file, and writes none; the real
# run's list is the same one, and `Library.load(dest)` then loads without error.
#
#   install.sh --dry-run          # print what would be copied, touch nothing
#   install.sh                    # copy into ~/.agents/skills
#   install.sh --dest <dir>       # copy somewhere else
#
# Layout at the destination: DECIDER.md at the root beside one directory per
# skill (that is what OpenJarvis's loader walks), and shelf/ alongside — no
# SKILL.md in it, so the loader skips it and the decider can still point there.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
dest="$HOME/.agents/skills"
dry=0

usage() { sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; }

while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) dry=1 ;;
        --dest) [ $# -ge 2 ] || { echo "--dest needs a directory" >&2; exit 2; }
                dest=$2; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
done

# One line per file, as a path relative to the destination root. The same list
# drives the dry run and the copy, so what it lists is what it copies.
payload() {
    echo "DECIDER.md"
    (cd "$here/skills" && find . -type f -not -path '*/__pycache__/*' -not -name '*.pyc' \
        | sed 's|^\./||')
    (cd "$here" && find shelf -type f -not -name '*.pyc')
}

# Where a destination-relative path comes from in this repo.
source_of() {
    case "$1" in
        DECIDER.md|shelf/*) echo "$here/$1" ;;
        *) echo "$here/skills/$1" ;;
    esac
}

files=$(payload | LC_ALL=C sort)
count=$(printf '%s\n' "$files" | wc -l)

printf '%s\n' "$files"
if [ "$dry" = 1 ]; then
    echo "would install $count files into $dest" >&2
    exit 0
fi

while IFS= read -r rel; do
    target="$dest/$rel"
    mkdir -p "$(dirname "$target")"
    cp -p "$(source_of "$rel")" "$target"
done <<EOF
$files
EOF
echo "installed $count files into $dest" >&2
