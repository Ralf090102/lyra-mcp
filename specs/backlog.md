# Backlog

## v3 candidate: measure
The reason to use Lyra: answer "is this config better?" with numbers.
- Golden question sets per project (`~/.lyra/golden/<project>.jsonl`: query, relevant document ids or a text the right document contains).
- `compare`: several argument sets over one golden set, in one call, one table back.
- Retrieval metrics without an LLM: hit@k, MRR, nDCG, with confidence intervals.
- A regression gate: fail when a target's scores drop against a saved run.

## Deferred from v2
- Branching pipelines (two retrievers fused, conditional steps). Why: both real pipelines are straight lines; a hook can fuse two retrievers today.
- A `custom` stage kind with free-form input and output (query rewriting, decomposition). Why: no current target needs one as its own stage.
- Progress messages during a cold start. Why: needs async tools; v2 reports whether a call was cold and how long it took.
- Drafting HTTP stages from an OpenAPI document. Why: a hand-written HTTP stage is about five lines.
- Streaming answers. Why: a tool result arrives whole anyway.
- Keeping a target's own document objects between stages (for rerankers that refuse plain dicts). Why: a three-line hook covers it.
- Connectors for command-line tools and for other MCP servers.
- Publishing to PyPI. Why: the user decides after v2 has been used for a while.

- `lyra init` writing hook files and recognising `src` layouts. Why: no current target needs either.
- One model server shared by several Claude sessions. Why: v2 stops idle workers after 15 minutes instead.

## Dropped from the old project note (2026-12-25)
- Re-measuring the worker speedup: it was for client claims that are no longer planned.
- Moving `eval_runner.py`'s Ollama setup: the runner goes away, and a hook decides for itself.
- A visual canvas.
