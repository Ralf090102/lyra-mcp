# Backlog

## Found in the user's trial of v3 (2026-12-31)
- **Measuring answers.** Whether a looser cutoff is worth it depends on what the model does with a weak passage, and `compare` stops at the passages. It takes three things: a variant that reaches the retrieval inside a `generate` stage; several runs per question, since the same question got different answers; and a check of whether an answer declines, is right, or adds something that no passage says. Orion's next version waits for this. It takes in two points deferred from v3 below: judging answers, and repeated runs.
- **A note when a variant changed nothing.** If every question has the same ranks, documents and characters as under the baseline, `compare` should say so, and that the variant may equal the project's own settings. Now it shows two equal rows without a note.
- **Say in the description of the tool `compare` that p is corrected** for the number of variants. Only the output schema says it, and Claude discounted a verdict a second time.
- **`examples/orion/`, `scripts/oracle.py` and the live tests** still have Orion's settings from before 2026-12-28: `k = 5`, and `wider` with its hook, which equals Orion's defaults now. For the owner's account, since the live tests have to pass.

## Deferred from v3
- Questions that need several passages, and nDCG. Why: one question per passage says the same with less to explain.
- Document ids or file names as the right answer. Why: they change with every re-chunking.
- Judging answers with a language model. Why: a target's own `evaluate` covers it, and a judge has to be measured first.
- Repeated runs for stages that don't give the same result twice (generation). Why: retrieval does, and v3 is about retrieval.
- Choosing the best of many settings by itself. Why: it needs far more questions than anybody has written yet.
- A held-out part of a question set that Lyra keeps apart. Why: `docs/measuring.md` says how to do it by hand; build it if people don't.
- A history of saved results.
- A key in the manifest for scores of which lower is better. Why: found by v3's bug sweep; a hook can turn a score around, and the docs say so.
- The table of `lyra compare` could name what each variant changes, such as `retrieve.k = 1`. Why: found by the fresh reader of ticket 09; `--json` and the tool have it, and whoever named the variant knows it.

## Deferred from v2
- Branching pipelines (two retrievers fused, conditional steps). Why: both real pipelines are straight lines; a hook can fuse two retrievers today.
- A `custom` stage kind with free-form input and output (query rewriting, decomposition). Why: no current target needs one as its own stage.
- Progress messages during a cold start. Why: needs async tools; v2 reports whether a call was cold and how long it took.
- Drafting HTTP stages from an OpenAPI document. Why: a hand-written HTTP stage is about five lines.
- Streaming answers. Why: a tool result arrives whole anyway.
- Keeping a target's own document objects between stages (for rerankers that refuse plain dicts). Why: a three-line hook covers it.
- Connectors for command-line tools and for other MCP servers.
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
