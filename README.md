# lyra-mcp

Typed pipeline-stage abstraction + MCP tool surface for RAG/agent pipelines — lets Claude read/run/modify individual pipeline stages (retrieve, rerank, generate, eval) as structured, typed calls instead of tracing and re-reading raw code each time.

**Status: Phase 1** — typed stage framework, proven against WiQAS's retrieval and reranking stages. No MCP server yet (Phase 2) and no second target project yet (Phase 3, Orion).

## Architecture: the subprocess boundary

WiQAS's internal code (`from src.retrieval.retriever import WiQASRetriever`, etc.) only imports cleanly inside **WiQAS's own venv**, because of its heavy ML dependencies (torch, chromadb, sentence-transformers). Rather than running Lyra itself inside WiQAS's venv — which would break down the moment a second, differently-built project (Orion, Phase 3) needs wrapping too — each Lyra stage invokes the target project's **own interpreter as a subprocess**, running a small bundled shim script that talks JSON over stdin/stdout.

```
Claude ──calls──> Lyra typed Stage ──subprocess──> target project's own venv
                   (stable interface,     runs a small runner shim script,
                    same every time)      talks JSON over stdin/stdout
```

Lyra itself stays a small, dependency-light project (pydantic only) — the framework (`src/lyra/core/`) has zero knowledge of WiQAS specifically, so the same `run_subprocess_stage` helper is what a future Orion adapter reuses unchanged.

A real gap this surfaced during implementation, worth knowing if you're wrapping a new project: **don't trust a code investigation's reported function signatures for the exact wire shape** — always confirm against the actual runtime output. Two mismatches turned up here that weren't visible from reading signatures alone: `SearchResult.to_dict()` serializes its `document_id` attribute under the JSON key `"id"`, and `RerankerManager.rerank_search_results()`'s output dicts omit `search_type` entirely. Both are handled in `SearchResultModel` (see its docstring in `src/lyra/adapters/wiqas/common.py`).

Also found live: WiQAS's own logging (a module-level `rich.Console()`) prints straight to stdout, which would have polluted the runner scripts' JSON-only stdout contract. Fixed on the Lyra side only (no WiQAS changes) with an OS-file-descriptor-level redirect — see `src/lyra/adapters/_shared/shim_io.py`. That helper is deliberately project-agnostic and lives outside any single adapter's folder, since the same stdout-pollution pattern is likely to show up again once a second project (Orion, Phase 3) gets wrapped — better to share it than duplicate it per adapter.

## Setup

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12.

```powershell
uv venv --python 3.12
uv sync
```

`.env.example` documents the two environment variables Lyra reads if your WiQAS checkout lives somewhere other than `D:\GitHub\WiQAS`. It's a template, not auto-loaded — nothing in this codebase reads `.env` — so set these as real environment variables in your shell/session:

```
WIQAS_REPO_ROOT=D:\GitHub\WiQAS
WIQAS_VENV_PYTHON=D:\GitHub\WiQAS\.venv\Scripts\python.exe
```

## Running tests

```powershell
# Unit tests (default) — fast, subprocess boundary mocked, no WiQAS needed
uv run pytest

# Integration test (opt-in) — needs a real WiQAS venv + an already-ingested
# Chroma collection at WIQAS_REPO_ROOT
uv run pytest -m integration -s
```

## Layout

```
src/lyra/
  core/            # StageConfig/StageInput/StageOutput, Stage ABC, the shared subprocess-boundary helper
  adapters/
    _shared/       # project-agnostic runner-script helpers (e.g. the stdout-redirect fix), reused by every adapter
    wiqas/         # WiQAS-specific typed stages (retrieval, reranking) + their runner shim scripts
  pipelines/       # PipelineGraph: load/validate a pipeline-as-data JSON graph (no executor yet — Phase 2)
  graphs/          # Example pipeline-as-data graphs
tests/
  unit/           # subprocess boundary mocked, run by default
  integration/    # opt-in (`pytest -m integration`), needs real WiQAS
```
