#!/bin/sh
# The addon install hook (hai-os machine/addons): sync this repo's environment, as install.sh's step 3 did before research was an addon.
# install.sh passes UV and PYTHON_PIN; a hand run falls back to PATH and the pin install.sh uses.
set -eu
cd "$(dirname "$0")/.."
"${UV:-uv}" sync --locked --python "${PYTHON_PIN:-3.12}" --extra dev
