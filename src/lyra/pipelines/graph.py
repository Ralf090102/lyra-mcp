"""Pipeline-as-data: load and validate a declarative stage graph.

Phase 1 only needs load/validate — no execution engine yet (that's Phase
2's run_pipeline). This module is shaped so that loader can consume a
PipelineGraph directly once it exists.

Wiring is deliberately an edge list (`[{from, to}, ...]`), not a nested
tree, so a future executor can do simple topological resolution: track
each stage's outputs as they complete, resolve each stage's input fields
from either an `external` input or a prior stage's output field.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StageSpec(BaseModel):
    """One stage instance in a pipeline graph.

    `type` is a stage_type string (see lyra.core.stage.Stage.stage_type,
    e.g. "wiqas.retrieval") — a future stage registry (Phase 2) resolves
    this to a concrete Stage subclass. `config` is that stage's raw config
    dict, validated against its own StageConfig subclass by whatever loads
    this graph, not by StageSpec itself (StageSpec doesn't know which
    concrete config type a given `type` string maps to).
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    type: str
    config: dict = Field(default_factory=dict)


class WireEndpoint(BaseModel):
    """One end of a wiring edge: either a prior stage's output field, or
    an external (pipeline-level) input by name. Exactly one of
    (stage & field) or external must be set.
    """

    model_config = ConfigDict(extra="forbid")

    stage: str | None = None
    field: str | None = None
    external: str | None = None

    @model_validator(mode="after")
    def _exactly_one_source(self) -> "WireEndpoint":
        is_stage_ref = self.stage is not None or self.field is not None
        is_external_ref = self.external is not None
        if is_stage_ref and is_external_ref:
            raise ValueError("WireEndpoint cannot set both stage/field and external")
        if is_stage_ref and (self.stage is None or self.field is None):
            raise ValueError("WireEndpoint referencing a stage needs both `stage` and `field`")
        if not is_stage_ref and not is_external_ref:
            raise ValueError("WireEndpoint must set either stage/field or external")
        return self


class WireEdge(BaseModel):
    """One `from -> to` connection between two WireEndpoints."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    from_: WireEndpoint = Field(alias="from")
    to: WireEndpoint


class PipelineGraph(BaseModel):
    """A full pipeline-as-data declaration: stages + how they're wired."""

    model_config = ConfigDict(extra="forbid")

    name: str
    description: str = ""
    stages: list[StageSpec]
    wiring: list[WireEdge]
    entrypoints: list[str] = Field(default_factory=list)
    output: WireEndpoint | None = None

    @model_validator(mode="after")
    def _wiring_references_known_stages(self) -> "PipelineGraph":
        known_ids = {s.id for s in self.stages}
        for edge in self.wiring:
            for endpoint, label in ((edge.from_, "from"), (edge.to, "to")):
                if endpoint.stage is not None and endpoint.stage not in known_ids:
                    raise ValueError(
                        f"wiring edge's `{label}` references unknown stage id: {endpoint.stage!r}"
                    )
        if self.output is not None and self.output.stage is not None:
            if self.output.stage not in known_ids:
                raise ValueError(f"output references unknown stage id: {self.output.stage!r}")
        return self

    @classmethod
    def load(cls, path: Path) -> "PipelineGraph":
        return cls.model_validate_json(path.read_text(encoding="utf-8"))
