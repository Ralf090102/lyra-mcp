"""Lyra MCP server — thin wiring only.

All real logic lives in pipelines/state.py, registry.py, and
pipelines/executor.py; this module registers 5 tools and delegates to
them. Design facts below are confirmed by reading the actually-installed
`mcp==2.1.1` SDK source directly (mcp/server/mcpserver/server.py,
utilities/func_metadata.py) rather than trusted from a paraphrase:

- Sync `def` tool functions run via `anyio.to_thread.run_sync`
  automatically (utilities/func_metadata.py: "A sync function runs on a
  worker thread") — so every tool here is plain sync, no async/await
  needed anywhere, and a slow, blocking Stage.run() call (up to 300s cold)
  never blocks the server's event loop.
- Any exception a tool raises IS caught by the SDK's own
  `_handle_call_tool` and converted to `CallToolResult(is_error=True, ...)`
  — but only a `ToolError` (from mcp.server.mcpserver.exceptions) gets its
  own message forwarded to the client. Anything else is treated as a
  crash and replaced with a generic "Error executing tool <name>",
  discarding the real message entirely (confirmed empirically: a raised
  UnknownStageIdError produced exactly that generic text on the wire, not
  its own "Unknown stage id..." message — see exceptions.py's ToolError/
  UnexpectedToolError docstrings for why). Lyra's own LyraError hierarchy
  is domain-level (used outside MCP too — tests, a future non-MCP
  consumer) and deliberately doesn't inherit from ToolError, so
  `_translate_lyra_errors` below re-raises any LyraError as a ToolError
  with the same message at this MCP-specific boundary, instead of
  coupling core/errors.py to the SDK.
"""

from __future__ import annotations

import contextlib
import functools
from collections.abc import AsyncIterator
from typing import Any, Callable, TypeVar

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import ValidationError

from lyra.core.errors import LyraError, StageConfigValidationError
from lyra.core.worker_pool import shutdown_all_workers
from lyra.mcp_models import StageInfo
from lyra.pipelines.executor import execute_graph
from lyra.pipelines.graph import PipelineGraph
from lyra.pipelines.state import PipelineRuntimeState, default_graph_path
from lyra.registry import STAGE_REGISTRY, get_entry


@contextlib.asynccontextmanager
async def _lifespan(app: MCPServer) -> AsyncIterator[dict]:
    """Terminates every live persistent worker when the session ends.

    Confirmed against the installed mcp==2.1.1 SDK source
    (mcp/server/lowlevel/server.py): Server.run() wraps the entire stdio
    session in `async with self.lifespan(self) as ...`, so this `finally`
    fires on normal session end (stdin EOF) — not just on an explicit
    shutdown call. core/worker_pool.py also registers an atexit hook as a
    defense-in-depth fallback for anything that bypasses this (e.g. a
    process aborted before the lifespan's __aexit__ can run).
    """
    try:
        yield {}
    finally:
        shutdown_all_workers()


mcp = MCPServer("lyra", lifespan=_lifespan)
_state = PipelineRuntimeState(PipelineGraph.load(default_graph_path()))

_F = TypeVar("_F", bound=Callable[..., Any])


def _translate_lyra_errors(fn: _F) -> _F:
    """Re-raise any LyraError as a ToolError with the same message.

    See module docstring: without this, the client only ever sees a
    generic "Error executing tool <name>" for anything that isn't already
    a ToolError, silently discarding every hand-written LyraError message
    in core/errors.py.
    """

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except LyraError as e:
            raise ToolError(str(e)) from e

    return wrapper  # type: ignore[return-value]


def _stage_info(stage_id: str) -> StageInfo:
    spec = _state.get_spec(stage_id)
    entry = get_entry(spec.type, STAGE_REGISTRY)
    return StageInfo(
        stage_id=stage_id,
        stage_type=spec.type,
        config=dict(spec.config),
        config_schema=entry.config_class.model_json_schema(),
        input_schema=entry.input_class.model_json_schema(),
        output_schema=entry.output_class.model_json_schema(),
    )


@mcp.tool(
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
)
@_translate_lyra_errors
def list_stages() -> list[StageInfo]:
    """List every stage in the currently loaded pipeline graph: its id,
    stage_type, current config, and full config/input/output JSON schema.
    Enough to call run_stage or set_stage_config without opening any
    adapter source file."""
    return [_stage_info(spec.id) for spec in _state.list_specs()]


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True))
@_translate_lyra_errors
def get_stage_config(stage_id: str) -> dict[str, Any]:
    """Get a stage's current persistent baseline config."""
    return _state.get_stage_config(stage_id)


@mcp.tool(
    annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True)
)
@_translate_lyra_errors
def set_stage_config(stage_id: str, config_overrides: dict[str, Any]) -> dict[str, Any]:
    """Persistently merge config_overrides into stage_id's baseline config
    (validated before committing — an invalid override is rejected, not
    partially applied). Affects every subsequent run_stage call that omits
    config_override, and every run_pipeline call. For a one-off comparison
    that shouldn't persist, pass config_override to run_stage instead."""
    return _state.set_stage_config(stage_id, config_overrides)


@mcp.tool(
    annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False, open_world_hint=False)
)
@_translate_lyra_errors
def run_stage(
    stage_id: str, input: dict[str, Any], config_override: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Run one stage from the loaded graph.

    If config_override is given, it's merged over the stage's persistent
    baseline config for this call only (not saved) — this is how to
    compare 2-3 configs on the same input without mutating shared state:
    call run_stage repeatedly with a different config_override each time,
    nothing to reset afterward. Omit config_override to use the current
    baseline unchanged.
    """
    spec = _state.get_spec(stage_id)
    entry = get_entry(spec.type, STAGE_REGISTRY)

    effective_config = {**spec.config, **(config_override or {})}
    try:
        stage_config = entry.config_class.model_validate(effective_config)
    except ValidationError as e:
        raise StageConfigValidationError(
            f"Effective config for stage {stage_id!r} ({spec.type}) is invalid: {e}"
        ) from e
    stage = entry.stage_class(stage_config)

    # `input`'s own validation is deliberately left as a raw pydantic
    # ValidationError here (not wrapped in a Lyra error type): unlike
    # config, this is plain MCP tool-argument validation, not a
    # stage/pipeline execution concept — the SDK's generic exception
    # handling already turns it into a clear, readable is_error response.
    stage_input = entry.input_class.model_validate(input)

    output = stage.run(stage_input)
    # by_alias=True: matches the schema list_stages advertises for this
    # stage's output_class (model_json_schema() defaults to aliasing) —
    # see pipelines/executor.py's matching comment for the bug this avoids.
    return output.model_dump(mode="json", by_alias=True)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=False))
@_translate_lyra_errors
def run_pipeline(external_inputs: dict[str, Any]) -> dict[str, Any]:
    """Run the entire loaded pipeline graph end to end (e.g. retrieve then
    rerank), using every stage's current persistent baseline config."""
    result = execute_graph(_state.graph, STAGE_REGISTRY, external_inputs)
    return {
        "output": result.output,  # already by_alias=True-dumped inside execute_graph
        "stage_outputs": {
            stage_id: out.model_dump(mode="json", by_alias=True)
            for stage_id, out in result.stage_outputs.items()
        },
    }


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
