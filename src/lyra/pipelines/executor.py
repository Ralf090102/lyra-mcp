"""Pipeline execution — the part Phase 1 deliberately deferred.

Pure Python, no I/O beyond what a Stage.run() implementation itself does.
Given a loaded PipelineGraph + a stage registry + external inputs: resolve
each stage's input from wiring, run stages in dependency order, produce
the final graph.output value.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from pydantic import ValidationError

from lyra.core.errors import (
    GraphCycleError,
    StageConfigValidationError,
    StageWiringResolutionError,
)
from lyra.core.stage import StageOutput
from lyra.pipelines.graph import PipelineGraph
from lyra.registry import StageRegistryEntry, get_entry


def topological_order(graph: PipelineGraph) -> list[str]:
    """Kahn's algorithm over stage-to-stage wiring edges.

    External-sourced edges (WireEndpoint.external set) impose no ordering
    constraint — only stage-to-stage edges do. Deterministic: among stages
    whose dependencies are satisfied at a given step, this is a tie-break
    using graph.stages' original list order, not the ordering algorithm
    itself — a graph whose stages array isn't already dependency-sorted
    still executes correctly (see test_topological_order_diamond_not_presorted).

    Raises GraphCycleError, listing every stage that never became ready,
    if a cycle remains after processing everything that can be.
    """
    stage_ids = [s.id for s in graph.stages]

    deps: dict[str, set[str]] = {sid: set() for sid in stage_ids}
    for edge in graph.wiring:
        if edge.from_.stage is not None and edge.to.stage is not None:
            deps[edge.to.stage].add(edge.from_.stage)

    dependents: dict[str, set[str]] = {sid: set() for sid in stage_ids}
    for sid, producers in deps.items():
        for producer in producers:
            dependents[producer].add(sid)

    in_degree = {sid: len(deps[sid]) for sid in stage_ids}
    ready = [sid for sid in stage_ids if in_degree[sid] == 0]
    order: list[str] = []

    while ready:
        ready.sort(key=stage_ids.index)  # tie-break: original list order
        current = ready.pop(0)
        order.append(current)
        for dependent in dependents[current]:
            in_degree[dependent] -= 1
            if in_degree[dependent] == 0:
                ready.append(dependent)

    if len(order) != len(stage_ids):
        stuck = [sid for sid in stage_ids if sid not in order]
        raise GraphCycleError(f"Cycle detected among stages: {', '.join(stuck)}")

    return order


@dataclass(frozen=True)
class ExecutionResult:
    output: Any
    """graph.output's resolved value, or a dict of every stage's output
    (by stage id, JSON-mode dumped) if graph.output is None."""

    stage_outputs: dict[str, StageOutput]
    """Every stage's typed output, by stage id."""


def execute_graph(
    graph: PipelineGraph,
    registry: Mapping[str, StageRegistryEntry],
    external_inputs: Mapping[str, Any],
) -> ExecutionResult:
    """Run every stage in `graph` in dependency order and resolve its output.

    `registry` is an explicit parameter (not a hardcoded STAGE_REGISTRY
    import) specifically so tests can inject fake in-memory stages.

    Raises UnknownStageTypeError / StageConfigValidationError building a
    stage; StageWiringResolutionError resolving a stage's input from
    wiring/external inputs; any StageError subclass a stage's own run()
    raises propagates unchanged — this function never catches a stage's
    own execution failure.
    """
    order = topological_order(graph)
    specs_by_id = {spec.id: spec for spec in graph.stages}
    stage_outputs: dict[str, StageOutput] = {}

    for stage_id in order:
        spec = specs_by_id[stage_id]
        entry = get_entry(spec.type, registry)

        try:
            stage_config = entry.config_class.model_validate(spec.config)
        except ValidationError as e:
            raise StageConfigValidationError(
                f"Stage {stage_id!r} ({spec.type}) has an invalid config: {e}"
            ) from e
        stage = entry.stage_class(stage_config)

        kwargs: dict[str, Any] = {}
        for edge in graph.wiring:
            if edge.to.stage != stage_id:
                continue
            field = edge.to.field
            if edge.from_.external is not None:
                if edge.from_.external not in external_inputs:
                    raise StageWiringResolutionError(
                        f"Stage {stage_id!r} field {field!r} is wired to external "
                        f"input {edge.from_.external!r}, which wasn't provided"
                    )
                kwargs[field] = external_inputs[edge.from_.external]
            else:
                producer_output = stage_outputs[edge.from_.stage]
                # by_alias=True: field names in a graph's wiring/output are
                # the same names advertised in list_stages' schemas (which
                # pydantic's model_json_schema() defaults to aliasing) —
                # dumping without by_alias would silently disagree with
                # that schema for any aliased field (e.g.
                # SearchResultModel.document_id / alias="id").
                producer_dict = producer_output.model_dump(by_alias=True)
                if edge.from_.field not in producer_dict:
                    raise StageWiringResolutionError(
                        f"Stage {stage_id!r} field {field!r} is wired from "
                        f"{edge.from_.stage!r}.{edge.from_.field!r}, which doesn't "
                        f"exist on that stage's output"
                    )
                kwargs[field] = producer_dict[edge.from_.field]

        try:
            stage_input = entry.input_class.model_validate(kwargs)
        except ValidationError as e:
            raise StageWiringResolutionError(
                f"Stage {stage_id!r}'s input couldn't be resolved from wiring: {e}"
            ) from e

        stage_outputs[stage_id] = stage.run(stage_input)

    # by_alias=True throughout: matches list_stages' advertised schemas
    # (model_json_schema() defaults to aliasing) — see the wiring
    # resolution comment above for the bug this avoids.
    if graph.output is None:
        resolved_output: Any = {
            sid: out.model_dump(mode="json", by_alias=True) for sid, out in stage_outputs.items()
        }
    elif graph.output.external is not None:
        resolved_output = external_inputs.get(graph.output.external)
    else:
        producer_output = stage_outputs[graph.output.stage]
        resolved_output = producer_output.model_dump(mode="json", by_alias=True)[graph.output.field]

    return ExecutionResult(output=resolved_output, stage_outputs=stage_outputs)
