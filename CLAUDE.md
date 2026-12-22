# pronis-research

The research lane and its engine plugin. The composition's own rules are in `../CLAUDE.md`, including the two that govern any plugin file.

- `synth.proxy_chat` sends no thinking switch through context, which applies the owner's research switch (pronis D.110); on Ollama's native path (the app on its own) it sends `"think": false` unless `PRONIS_RESEARCH_THINK=1`.
- `tests/test_plugin.py` is where a constant restated in the plugin file is pinned against its heavy sibling: this repo's venv can import both, engine's cannot.

- `synth.proxy_chat` sends `x-pronis-audience: trusted` and `x-pronis-kind: research`; without it the lane calls a model with no constitution at all, and nothing errors (`machine/contracts/test_audience_seam.py` pins the name).
