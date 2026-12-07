#!/bin/sh
# The addon install hook (hai-os machine/addons): sync this repo's environment, as install.sh's step 3 did before research was an addon.
# install.sh passes UV and PYTHON_PIN; a hand run falls back to PATH and the pin install.sh uses.
set -eu
cd "$(dirname "$0")/.."
# --reinstall-package: this exact sync uninstalls the old hai-research dist a rename left beside this one, and its
# RECORD takes the hai-* scripts this package still declares (pronis install.sh step 3, 2026-12-07).
"${UV:-uv}" sync --locked --python "${PYTHON_PIN:-3.12}" --extra dev --reinstall-package research
