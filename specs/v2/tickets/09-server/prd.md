# 09 MCP server

`server.py` rewritten on the engine. Five tools.

## Tools
| Tool | Arguments | Returns |
|---|---|---|
| `list_projects` | none | per project: name, worker state (`none` if every stage has a `url`), stages as `name: kind (lock status)`, with `over HTTP` for a `url`, pipelines with the inputs they need, or the manifest's problems |
| `describe_stage` | `project`, `stage` | call or URL, input mapping, current args, tunable parameters with type and default, lock status and date |
| `run_stage` | `project`, `stage`, `input`, `args?`, `documents_from?`, `max_chars?` | run id, result, seconds, cold, warnings |
| `run_pipeline` | `project`, `pipeline`, `input`, `args?`, `max_chars?` | status; the last step in full; earlier steps as run id, seconds, and document ids with scores; on failure the failed step and its error |
| `stop_project` | `project` | whether a worker was running; frees its memory |

1. **Text is cut** to `max_chars` per document and per answer (default 500, 0 for everything), marked `truncated: true` with the full length. Metadata values are cut the same way.
2. **Cut documents can't be fed back**: a document in `input` with `truncated: true` is an `InputError` that says to use `documents_from` with the run id.
3. **Every failure reaches the client as text** (D1): any `LyraError` as its own message; anything else as the exception's type and message, with the traceback on stderr. Characters that UTF-8 can't hold (half a surrogate pair in a target's message) are replaced, since the client would otherwise get nothing. A failed pipeline is a normal result with `status: "failed"`, since it carries finished steps (D7).
4. **Nothing in a tool call chooses a program, path, URL, header or hook** (D8). Those come from the manifest only, and `describe_stage` shows header names, never values.
5. **Starting never fails because of a manifest.** With no projects, or only broken ones, the server starts and `list_projects` says what to do (`lyra init <repo>`).
6. All workers stop when the session ends, a running call included. Tools are async and run the engine through `anyio.to_thread.run_sync(..., abandon_on_cancel=True)`: with plain sync tools, the SDK's shutdown waits for the running call, up to its full time limit.
7. Every tool returns a typed model with named fields, so its output schema means something.
8. No engine call runs on the main thread or the event loop's thread (06).
9. Tool descriptions are written for a model that has never seen Lyra: what to call first, what `documents_from` is for, that a cold call can take minutes.

## Decisions
- `run_stage` and `run_pipeline` carry `read_only_hint=False`, since Lyra can't know what a target does. `list_projects` and `describe_stage` are read-only.
- `describe_stage` answers from the lock when the stage is `checked`, so it is instant; otherwise it starts the worker.

**May touch:** `pyproject.toml` (lint exclusions for `server.py` and `mcp_models.py` only), `src/lyra/server.py`, `src/lyra/mcp_models.py`, `tests/unit/test_server.py`, `tests/integration/test_stdio.py`

**Must not touch:** `src/lyra/engine.py`, `src/lyra/cli.py`, `src/lyra/models.py`, `src/lyra/registry.py`
