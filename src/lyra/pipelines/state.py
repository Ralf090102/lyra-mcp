"""The mutable "currently loaded graph" a running Lyra server wraps.

Not persisted to disk — set_stage_config's mutations live only for the
server process's lifetime. Zero dependency on `mcp` at all, so this is
testable without ever importing the SDK.
"""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import ValidationError

from lyra.core.errors import StageConfigValidationError, UnknownStageIdError
from lyra.pipelines.graph import PipelineGraph, StageSpec
from lyra.registry import STAGE_REGISTRY, get_entry


def default_graph_path() -> Path:
    """LYRA_GRAPH_PATH env var, else the bundled graphs/wiqas_query_pipeline.json.

    Same env-var-with-hardcoded-fallback pattern as
    adapters/wiqas/common.py's default_wiqas_repo_root().
    """
    env = os.environ.get("LYRA_GRAPH_PATH")
    if env:
        return Path(env)
    return Path(__file__).resolve().parent.parent / "graphs" / "wiqas_query_pipeline.json"


class PipelineRuntimeState:
    """Wraps one in-memory PipelineGraph for the lifetime of a server process."""

    def __init__(self, graph: PipelineGraph) -> None:
        self._graph = graph
        self._specs_by_id: dict[str, StageSpec] = {spec.id: spec for spec in graph.stages}

    @property
    def graph(self) -> PipelineGraph:
        return self._graph

    def list_specs(self) -> list[StageSpec]:
        return list(self._graph.stages)

    def get_spec(self, stage_id: str) -> StageSpec:
        try:
            return self._specs_by_id[stage_id]
        except KeyError:
            known = ", ".join(sorted(self._specs_by_id.keys()))
            raise UnknownStageIdError(
                f"Unknown stage id {stage_id!r}. Known ids in the loaded graph: {known}"
            ) from None

    def get_stage_config(self, stage_id: str) -> dict:
        return dict(self.get_spec(stage_id).config)

    def set_stage_config(self, stage_id: str, overrides: dict) -> dict:
        """Shallow-merge `overrides` into stage_id's persistent baseline
        config, validated against its ConfigClass before committing.

        Raises StageConfigValidationError (mutation rejected, not
        partially applied) if the merged config doesn't validate.
        """
        spec = self.get_spec(stage_id)
        merged = {**spec.config, **overrides}

        entry = get_entry(spec.type, STAGE_REGISTRY)
        try:
            entry.config_class.model_validate(merged)
        except ValidationError as e:
            raise StageConfigValidationError(
                f"Config override for stage {stage_id!r} ({spec.type}) is invalid: {e}"
            ) from e

        spec.config = merged  # StageSpec isn't frozen, only StageConfig is
        return dict(spec.config)
