"""Tool-output-only models for the MCP server.

Kept separate from registry.py/core/stage.py because these mix
registry-level data (schemas) with runtime state (current per-stage-id
config) — an MCP-layer concern, not a core/registry concern. Plain
BaseModels, not StageOutput subclasses: these describe registry/runtime
metadata, not a stage's own run() output.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict


class StageInfo(BaseModel):
    """Everything an agent needs to know about one stage in the loaded
    graph, without opening any file under adapters/<project>/ — its
    current config plus the full config/input/output JSON schema."""

    model_config = ConfigDict(extra="forbid")

    stage_id: str
    stage_type: str
    config: dict
    config_schema: dict
    input_schema: dict
    output_schema: dict


class RunPipelineResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    output: Any
    stage_outputs: dict[str, dict]
