"""Tests for the pipeline executor — fully known spec, no external unknowns.

Uses fake in-memory Stage subclasses (no subprocess, no WiQAS) injected via
an explicit registry parameter, matching the mocked-boundary style already
used elsewhere in this test suite.
"""

from __future__ import annotations

import pytest

from lyra.core.errors import (
    GraphCycleError,
    StageConfigValidationError,
    StageWiringResolutionError,
    UnknownStageTypeError,
)
from lyra.core.stage import Stage, StageConfig, StageInput, StageOutput
from lyra.pipelines.executor import execute_graph, topological_order
from lyra.pipelines.graph import PipelineGraph, StageSpec, WireEdge, WireEndpoint
from lyra.registry import StageRegistryEntry


# --- Fake stages -------------------------------------------------------


class FakeMultiplyConfig(StageConfig):
    multiplier: int = 1


class OneInput(StageInput):
    value: int


class OneOutput(StageOutput):
    result: int


class FakeMultiplyStage(Stage[FakeMultiplyConfig, OneInput, OneOutput]):
    stage_type = "fake.multiply"

    def run(self, stage_input: OneInput) -> OneOutput:
        return OneOutput(result=stage_input.value * self.config.multiplier)


class TwoInput(StageInput):
    a: int
    b: int


class TwoOutput(StageOutput):
    result: int


class FakeSumStage(Stage[StageConfig, TwoInput, TwoOutput]):
    stage_type = "fake.sum"

    def run(self, stage_input: TwoInput) -> TwoOutput:
        return TwoOutput(result=stage_input.a + stage_input.b)


class EmptyConfig(StageConfig):
    pass


class AliasedInput(StageInput):
    value: int


class AliasedOutput(StageOutput):
    # Mirrors SearchResultModel's own document_id/alias="id" shape — this
    # is exactly the pattern that exposed a real bug: model_dump()
    # defaults to by_alias=False but model_json_schema() defaults to
    # by_alias=True, so an unaliased dump silently disagreed with the
    # schema list_stages advertises for the same field.
    from pydantic import Field as _Field

    document_id: str = _Field(alias="id")


class AliasedStage(Stage[EmptyConfig, AliasedInput, AliasedOutput]):
    stage_type = "fake.aliased"

    def run(self, stage_input: AliasedInput) -> AliasedOutput:
        return AliasedOutput(id=f"doc-{stage_input.value}")


FAKE_REGISTRY = {
    "fake.multiply": StageRegistryEntry(
        stage_type="fake.multiply",
        stage_class=FakeMultiplyStage,
        config_class=FakeMultiplyConfig,
        input_class=OneInput,
        output_class=OneOutput,
    ),
    "fake.sum": StageRegistryEntry(
        stage_type="fake.sum",
        stage_class=FakeSumStage,
        config_class=EmptyConfig,
        input_class=TwoInput,
        output_class=TwoOutput,
    ),
    "fake.aliased": StageRegistryEntry(
        stage_type="fake.aliased",
        stage_class=AliasedStage,
        config_class=EmptyConfig,
        input_class=AliasedInput,
        output_class=AliasedOutput,
    ),
}


def _endpoint(*, stage: str | None = None, field: str | None = None, external: str | None = None):
    return WireEndpoint(stage=stage, field=field, external=external)


def _edge(frm, to):
    return WireEdge(**{"from": frm, "to": to})


# --- topological_order ---------------------------------------------------


def test_topological_order_linear_two_stage():
    graph = PipelineGraph(
        name="linear",
        stages=[
            StageSpec(id="retrieve", type="fake.multiply", config={}),
            StageSpec(id="rerank", type="fake.multiply", config={}),
        ],
        wiring=[
            _edge(_endpoint(external="x"), _endpoint(stage="retrieve", field="value")),
            _edge(_endpoint(stage="retrieve", field="result"), _endpoint(stage="rerank", field="value")),
        ],
    )
    assert topological_order(graph) == ["retrieve", "rerank"]


def test_topological_order_diamond_not_presorted():
    # Deliberately listed NOT in dependency order (d first) — proves a
    # real topological sort, not "run graph.stages array order".
    graph = PipelineGraph(
        name="diamond",
        stages=[
            StageSpec(id="d", type="fake.sum", config={}),
            StageSpec(id="b", type="fake.multiply", config={"multiplier": 2}),
            StageSpec(id="c", type="fake.multiply", config={"multiplier": 3}),
            StageSpec(id="a", type="fake.multiply", config={"multiplier": 1}),
        ],
        wiring=[
            _edge(_endpoint(external="x"), _endpoint(stage="a", field="value")),
            _edge(_endpoint(stage="a", field="result"), _endpoint(stage="b", field="value")),
            _edge(_endpoint(stage="a", field="result"), _endpoint(stage="c", field="value")),
            _edge(_endpoint(stage="b", field="result"), _endpoint(stage="d", field="a")),
            _edge(_endpoint(stage="c", field="result"), _endpoint(stage="d", field="b")),
        ],
    )
    order = topological_order(graph)
    assert order.index("a") < order.index("b")
    assert order.index("a") < order.index("c")
    assert order.index("b") < order.index("d")
    assert order.index("c") < order.index("d")


def test_topological_order_cycle_raises():
    graph = PipelineGraph(
        name="cyclic",
        stages=[
            StageSpec(id="p", type="fake.multiply", config={}),
            StageSpec(id="q", type="fake.multiply", config={}),
        ],
        wiring=[
            _edge(_endpoint(stage="q", field="result"), _endpoint(stage="p", field="value")),
            _edge(_endpoint(stage="p", field="result"), _endpoint(stage="q", field="value")),
        ],
    )
    with pytest.raises(GraphCycleError):
        topological_order(graph)


# --- execute_graph ---------------------------------------------------


def test_execute_diamond_graph_end_to_end():
    graph = PipelineGraph(
        name="diamond",
        stages=[
            StageSpec(id="d", type="fake.sum", config={}),
            StageSpec(id="b", type="fake.multiply", config={"multiplier": 2}),
            StageSpec(id="c", type="fake.multiply", config={"multiplier": 3}),
            StageSpec(id="a", type="fake.multiply", config={"multiplier": 1}),
        ],
        wiring=[
            _edge(_endpoint(external="x"), _endpoint(stage="a", field="value")),
            _edge(_endpoint(stage="a", field="result"), _endpoint(stage="b", field="value")),
            _edge(_endpoint(stage="a", field="result"), _endpoint(stage="c", field="value")),
            _edge(_endpoint(stage="b", field="result"), _endpoint(stage="d", field="a")),
            _edge(_endpoint(stage="c", field="result"), _endpoint(stage="d", field="b")),
        ],
        output=_endpoint(stage="d", field="result"),
    )
    result = execute_graph(graph, FAKE_REGISTRY, {"x": 5})
    # a=5*1=5, b=5*2=10, c=5*3=15, d=10+15=25
    assert result.output == 25
    assert result.stage_outputs["a"].result == 5
    assert result.stage_outputs["d"].result == 25


def test_execute_output_none_returns_dict_of_all_outputs():
    graph = PipelineGraph(
        name="single",
        stages=[StageSpec(id="a", type="fake.multiply", config={"multiplier": 2})],
        wiring=[_edge(_endpoint(external="x"), _endpoint(stage="a", field="value"))],
        output=None,
    )
    result = execute_graph(graph, FAKE_REGISTRY, {"x": 3})
    assert result.output == {"a": {"result": 6}}


def test_execute_unknown_stage_type_raises():
    graph = PipelineGraph(
        name="bad-type",
        stages=[StageSpec(id="a", type="does.not.exist", config={})],
        wiring=[],
    )
    with pytest.raises(UnknownStageTypeError):
        execute_graph(graph, FAKE_REGISTRY, {})


def test_execute_invalid_stage_config_raises_stage_config_validation_error():
    graph = PipelineGraph(
        name="bad-config",
        stages=[StageSpec(id="a", type="fake.multiply", config={"not_a_real_field": 1})],
        wiring=[],
    )
    with pytest.raises(StageConfigValidationError):
        execute_graph(graph, FAKE_REGISTRY, {})


def test_execute_missing_required_wiring_raises_stage_wiring_resolution_error():
    # "a" needs a `value` field but nothing wires it (no external, no
    # upstream stage) — the stage's own required-field validation should
    # surface as StageWiringResolutionError, not a raw pydantic error.
    graph = PipelineGraph(
        name="unwired",
        stages=[StageSpec(id="a", type="fake.multiply", config={})],
        wiring=[],
    )
    with pytest.raises(StageWiringResolutionError):
        execute_graph(graph, FAKE_REGISTRY, {})


def test_execute_output_field_resolution_uses_field_alias():
    # Regression test for a real bug found via live MCP testing:
    # list_stages advertises schemas via model_json_schema() (defaults to
    # by_alias=True), but a naive model_dump(mode="json") (defaults to
    # by_alias=False) silently disagreed with that schema for any aliased
    # field (SearchResultModel.document_id / alias="id" in production).
    # graph.output resolution must dump by_alias=True to match.
    graph = PipelineGraph(
        name="aliased",
        stages=[StageSpec(id="a", type="fake.aliased", config={})],
        wiring=[_edge(_endpoint(external="x"), _endpoint(stage="a", field="value"))],
        output=_endpoint(stage="a", field="id"),
    )
    result = execute_graph(graph, FAKE_REGISTRY, {"x": 7})
    assert result.output == "doc-7"


def test_execute_output_none_uses_field_alias_in_full_dict():
    graph = PipelineGraph(
        name="aliased",
        stages=[StageSpec(id="a", type="fake.aliased", config={})],
        wiring=[_edge(_endpoint(external="x"), _endpoint(stage="a", field="value"))],
        output=None,
    )
    result = execute_graph(graph, FAKE_REGISTRY, {"x": 7})
    assert result.output == {"a": {"id": "doc-7"}}  # not {"document_id": ...}


def test_execute_wired_external_not_provided_raises_stage_wiring_resolution_error():
    graph = PipelineGraph(
        name="missing-external",
        stages=[StageSpec(id="a", type="fake.multiply", config={})],
        wiring=[_edge(_endpoint(external="x"), _endpoint(stage="a", field="value"))],
    )
    with pytest.raises(StageWiringResolutionError):
        execute_graph(graph, FAKE_REGISTRY, {})  # "x" not in external_inputs
