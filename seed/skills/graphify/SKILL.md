---
name: graphify
description: Use for any question about a codebase, its architecture, file relationships, or project content
  — especially when graphify-out/ exists, where the question should be treated as a graphify query first.
  Turns any input (code, docs, papers, images, videos) into a persistent knowledge graph with god nodes,
  community detection, and query/path/explain tools.
---

# graphify

Turn a folder of code, docs, papers, images or video into a persistent knowledge
graph — community detection, an EXTRACTED/INFERRED/AMBIGUOUS audit trail, and
three outputs: interactive HTML, GraphRAG-ready JSON, and a plain-language
`GRAPH_REPORT.md`.

**`graphify-out/` exists in the project → answer the question as a graphify query
first**, before reading files.

## Commands

```
/graphify [<path>|<github-url>...]   full pipeline (--update for incremental, --mode deep for richer edges)
/graphify query "<question>"         BFS traversal; --dfs traces one path, --budget N caps the answer
/graphify path "A" "B"               shortest path between two concepts
/graphify explain "<node>"           plain-language explanation of one node
/graphify add <url>                  fetch a URL into ./raw and update the graph
```
Export flags: `--obsidian`, `--wiki`, `--svg`, `--graphml`, `--neo4j`, `--falkordb`,
`--mcp`, `--watch`. `--help` prints the usage block and stops.

## The pipeline, and its guards

`reference.md` holds the full runbook — read it before running the pipeline, not
before answering a query. Its shape: detect files → extract (AST pass for code,
parallel semantic subagents for content) → merge → build, cluster, export → health
check → label communities → export again → manifest. Three guards are the whole
reason the steps are written out: an empty extraction never overwrites a good
`graph.json`; a shrink in node count refuses the write rather than forcing past it;
a file whose chunk failed stays unstamped so the next `--update` re-queues it.

## Self-check

`GRAPH_REPORT.md` names the communities you labelled, and `graphify query` on a
question you already know the answer to returns it with its source nodes.
