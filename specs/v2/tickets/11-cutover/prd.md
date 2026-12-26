# 11 Remove v1, rewrite the docs

## Behaviour
1. **Delete** `src/lyra/core/`, `adapters/`, `pipelines/`, `graphs/`, `registry.py`, their tests, the lint exclusions from 01, and `WIQAS_*`, `ORION_*` and `LYRA_GRAPH_PATH` everywhere. No path of the owner's machine is left in the package.
2. **README**, for a reader who has never heard of Lyra, in this order: what it does in three sentences; install; wrap a RAG in five minutes (`init`, edit, `check`, register with Claude Code); the five tools with one real example each; the manifest reference; hooks with one example; HTTP; troubleshooting by error message; security (a manifest and its hooks run code as you; tool calls can't change what is launched). The development diary goes; git keeps it.
3. **`docs/wrapping-a-rag.md`** replaces the adapter runbook: the checks that found real bugs (a documented entry point that doesn't run, live service dependencies, choosing a query the data answers), rewritten for manifests. The old `docs/adapter-runbook.md` was never committed; the user's local copy is deleted only on their word.
4. **`docs/design.md`**: the modules, the wire format and the decisions, one page.
5. **`CLAUDE.md`** for the repo: commands, layout, the rule that the worker stays standard library only and Python 3.9, how to run live tests, and which tickets need the owner's account.
6. **`CHANGELOG.md`** with 0.2.0, naming what a v1 user has to change. Version 0.2.0 in `pyproject.toml`.
7. `.mcp.json.example` and `.env.example`: the first is updated, the second removed, since no variable is required any more. `.mcp.json` leaves git: `.gitignore` already names it, but it was committed with one machine's paths. A checkout that merges this loses its copy, so 12 looks at the entry first.
8. **CI** loses the list of v1 tests that Linux skips.

## Non-goals
Any behaviour change in v2 modules. A bug found here goes back to its ticket.

**May touch:** `README.md`, `CHANGELOG.md`, `CLAUDE.md`, `.env.example`, `.mcp.json`, `.mcp.json.example`, `.github/workflows/ci.yml`, `pyproject.toml`, `uv.lock`, `docs/`, `src/lyra/core/`, `src/lyra/adapters/`, `src/lyra/pipelines/`, `src/lyra/graphs/`, `src/lyra/registry.py`, `src/lyra/__init__.py`, `tests/`

**Must not touch:** `src/lyra/engine.py`, `src/lyra/server.py`, `src/lyra/runtime/`, `src/lyra/worker/`, `src/lyra/manifest.py`, `examples/`
