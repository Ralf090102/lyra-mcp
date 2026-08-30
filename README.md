# lyra-mcp

Typed pipeline-stage abstraction + MCP tool surface for RAG/agent pipelines — lets Claude read/run/modify individual pipeline stages (retrieve, rerank, generate, eval) as structured, typed calls instead of tracing and re-reading raw code each time.

**Status: Phase 2** — the MCP server is live: `list_stages`, `get_stage_config`, `set_stage_config`, `run_stage`, `run_pipeline`, verified end-to-end over the real stdio protocol against live WiQAS. No second target project yet (Phase 3, Orion).

## Running the MCP server

```powershell
uv run lyra-mcp
```

Registered with this session's Claude Code project (`.mcp.json`, generated via `claude mcp add`):
```powershell
claude mcp add lyra -s project -e WIQAS_REPO_ROOT="D:\GitHub\WiQAS" -e WIQAS_VENV_PYTHON="D:\GitHub\WiQAS\.venv\Scripts\python.exe" -- uv run --project D:\GitHub\lyra-mcp lyra-mcp
```
New MCP servers load at Claude Code session start — restart/reconnect the session for `lyra`'s tools to appear.

### Tools

- **`list_stages()`** — every stage in the loaded graph (`graphs/wiqas_query_pipeline.json` by default, override with `LYRA_GRAPH_PATH`): id, type, current config, and full config/input/output JSON schema. Enough to call the other tools without opening any adapter source file.
- **`get_stage_config(stage_id)`** / **`set_stage_config(stage_id, config_overrides)`** — read/persistently mutate a stage's baseline config (validated before committing).
- **`run_stage(stage_id, input, config_override=None)`** — run one stage. `config_override` merges over the baseline for that call only, without persisting — the way to compare configs on the same input (call repeatedly with a different override each time, nothing to reset).
- **`run_pipeline(external_inputs)`** — run the whole loaded graph end to end via `pipelines/executor.py`'s topological-order executor.

### Real bugs found building this (Phase 2)

Two contract mismatches only surfaced through live protocol testing, not unit tests — both are why the project's test-first-workflow rule treats "touching a real external system" as its own verification step:

- **Client-visible errors were silently generic.** The installed MCP SDK (`mcp==2.1.1`) only forwards a raised exception's own message to the client when it's the SDK's own `ToolError` — anything else (including Lyra's own `LyraError` hierarchy) becomes a bare `"Error executing tool <name>"`, discarding every hand-written error message. Fixed with a `_translate_lyra_errors` decorator in `server.py` that re-raises any `LyraError` as a `ToolError` with the same text, at the MCP boundary only (`core/errors.py` stays independent of the SDK).
- **Schema and actual data disagreed on field names.** `model_json_schema()` defaults to `by_alias=True`; `model_dump()` defaults to `by_alias=False`. `list_stages` advertised `SearchResultModel`'s aliased field as `"id"`, but `run_stage`/`run_pipeline` were returning it as `"document_id"` — a real schema/data mismatch an agent trusting the advertised schema would hit immediately. Fixed by adding `by_alias=True` everywhere a `StageOutput` gets dumped for an external caller (`pipelines/executor.py`, `server.py`).

Also confirmed empirically (not assumed): a bare `dict` return-type annotation does **not** produce structured content from this SDK version — only a parameterized `dict[str, Any]` (or a real pydantic model) does; sync `def` tool functions are automatically offloaded to a worker thread (`anyio.to_thread.run_sync`), so no manual `async`/`await` was needed anywhere in `server.py`.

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
