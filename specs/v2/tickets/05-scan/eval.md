# 05 Eval

- **Claude-runs:** `uv run pytest tests/unit/test_scan.py`, one test per ranking rule.
- **Claude-runs:** the toy RAG's draft loads with `load_manifest`, and its retrieve and rerank stages equal the hand-written fixture manifest's `call` and `input`.
- **Claude-runs:** a fixture repo whose modules raise on import and write a marker file still gets a draft, and the marker file doesn't exist afterwards.
- **Claude-runs:** a repo with no candidate gives a draft that says so in `notes` and a commented template; no exception.
- **Claude-runs, owner's account:** on the real Orion and WiQAS repos the active retrieve and rerank stages are `src.retrieval.retriever:<Class>().query` and `src.retrieval.reranker:RerankerManager().rerank_search_results`, WiQAS's `formatted` parameter is pointed out, and each scan takes under 10 seconds.

Edge cases: a UTF-8 BOM, a syntax error, two classes of one name in two modules, a method defined only in a base class (noted, not resolved), a namespace package without `__init__.py`.

Done when CI is green and the owner's-account check is pasted as evidence. A builder on the other account leaves that one check open for the coordinator.
