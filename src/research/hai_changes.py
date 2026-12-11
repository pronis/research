"""The old name of `research.changes`, kept while a caller may still import it (F7b removes it)."""

import sys

from research import changes

sys.modules[__name__] = changes
