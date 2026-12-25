# 07 Eval

Tests use a fake connector that records its calls. The merged wave then runs `tests/integration/test_toy_end_to_end.py`, written by the coordinator, with real workers.

- **Claude-runs:** `uv run pytest tests/unit/test_engine.py tests/unit/test_lock.py`.
- **Claude-runs (D6):** a missing pipeline input, an unknown stage, an unknown argument name (with a lock) and a wrong input type each fail with the fake connector having recorded no call.
- **Claude-runs (D7):** the second step fails: the result has the first step's documents and run id, and a rerank with `documents_from` set to that id gets the full documents.
- **Claude-runs (D9):** a lock with `formatted`, a live signature without it: a run that doesn't pass it warns by name; a run that does is a `ContractError` naming it.
- **Claude-runs:** editing the manifest's `args` between two runs changes the second run without a new `Engine`; editing the hooks file marks its stages `stale` and stops the worker once.
- **Claude-runs:** args given for one run aren't there in the next.
- **Claude-runs (merged wave):** the toy RAG runs retrieve, rerank, generate and evaluate as one pipeline through real workers, on both systems.

Edge cases: a manifest deleted between calls, a manifest that becomes broken (old worker stopped, problems reported), run 21 pushing out run 1, two threads running stages of two projects at the same time, an evaluate stage without `reference`.

Done when CI is green, the merged-wave test included.
