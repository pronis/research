# Catalog notes

The hand-written tier of the reference catalog. `catalog/` beside this directory
is regenerated wholesale by `../export_catalog.py`, which deletes it first —
nothing here is ever rewritten from a machine.

One file per entry, `<kind>-<name>.md`:

```
---
entry: cli:rg          # or kind: + name: to declare an entry no scan can see
load_bearing: 4        # 1-5, how much of the setup stops working without it
install: ...           # optional override of the generated step
undo: ...              # optional override
languages: [Python]    # optional; which languages the entry serves
detect: [ripgrep]      # optional extra names that count as "already present"
opinion: ...           # annotation only — gaps.py never branches on it
---

Why the entry matters, in a sentence or two.
```

`load_bearing` is the ordering `gaps.py` falls back to on an empty inventory,
where nothing else about the user is known yet. It is a claim about the
reference setup, not about the reader.
