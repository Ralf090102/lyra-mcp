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
- Results that name the arguments they ran with. Why: found in the smoke run; Claude got two documents where it expected five and suspected a leftover argument, while the target had dropped the low scores.
- Publishing to PyPI. Why: the user decides after v2 has been used for a while.

- `lyra init` recognising `src` layouts. Why: no current target needs it.
- One model server shared by several Claude sessions. Why: v2 stops idle workers after 15 minutes instead.

## What `lyra init` left to do by hand
Found in ticket 10 on Orion and WiQAS. `retrieve` and `rerank` were right as drafted, functions and inputs; these edits were needed:
- **A hooks file for `generate`, on both.** The class needs a config, which the draft says. It could also write the hooks file: the constructor with a gap for its argument, and the call.
- **`formatted = false` for WiQAS's `retrieve`.** The draft points at the parameter; it could set it, since with `true` the function returns one text and the check fails.
- **`enable_reranking = false` for `retrieve`, on both.** The default is `true`, so with the drafted `rerank` stage the documents are reranked twice, and the draft doesn't say so. It could, when both stages are drafted.
- **One set of models for WiQAS's three stages.** Its generator builds a retriever and a reranker of its own, so the drafted `WiQASRetriever()` and `RerankerManager()` loaded both models twice. One set takes about 9 GB; with two, `lyra check` ran out of memory on a machine with 16 GB. The stages now go through the generator's (`hooks:generator().retriever.query`). The draft could notice a generator that builds the drafted retriever, and say so. On Orion, whose models are small, it didn't matter.
- **Errors returned as an answer, on both.** Orion apologises and sets `metadata.error`, WiQAS returns `[Error: ...`. Nothing in the source's signatures shows it, so it belongs in the guide for wrapping a RAG, not in the draft.
- **`evaluate` for WiQAS.** Its scorer lies in a folder that no import can name. The draft lists those files, and more can't be had without running them.
- The arguments, the check's question and its reference: only the user knows them.

Found in ticket 12 by an agent that wrapped a public RAG with only the README:
- **No stage found.** That RAG builds its retriever and generator from parts, so `lyra init` only said "no stage was found". It could name the classes it saw and why each was left out, and draft the hooks file.

## Dropped from the old project note (2026-12-25)
- Re-measuring the worker speedup: it was for client claims that are no longer planned.
- Moving `eval_runner.py`'s Ollama setup: the runner goes away, and a hook decides for itself.
- A visual canvas.
