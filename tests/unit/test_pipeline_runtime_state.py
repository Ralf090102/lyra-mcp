"""Tests for PipelineRuntimeState — fully known spec, zero dependency on mcp."""

from __future__ import annotations

from pathlib import Path

import pytest

from lyra.core.errors import StageConfigValidationError, UnknownStageIdError
from lyra.pipelines.graph import PipelineGraph, StageSpec, WireEdge, WireEndpoint
from lyra.pipelines.state import PipelineRuntimeState, default_graph_path
from lyra.registry import StageRegistryEntry
from tests.unit.test_executor import FAKE_REGISTRY  # reuse fake stage fixtures


def _graph() -> PipelineGraph:
    return PipelineGraph(
        name="test",
        stages=[
            StageSpec(id="a", type="fake.multiply", config={"multiplier": 2}),
        ],
        wiring=[
            WireEdge(
                **{"from": WireEndpoint(external="x")},
                to=WireEndpoint(stage="a", field="value"),
            )
        ],
    )


def test_default_graph_path_env_var_override(monkeypatch):
    monkeypatch.setenv("LYRA_GRAPH_PATH", r"D:\somewhere\custom_graph.json")
    assert default_graph_path() == Path(r"D:\somewhere\custom_graph.json")


def test_default_graph_path_falls_back_to_bundled_graph(monkeypatch):
    monkeypatch.delenv("LYRA_GRAPH_PATH", raising=False)
    path = default_graph_path()
    assert path.name == "wiqas_query_pipeline.json"
    assert path.exists()


def test_list_specs_returns_all_stages():
    state = PipelineRuntimeState(_graph())
    ids = [s.id for s in state.list_specs()]
    assert ids == ["a"]


def test_get_spec_unknown_id_raises():
    state = PipelineRuntimeState(_graph())
    with pytest.raises(UnknownStageIdError):
        state.get_spec("does-not-exist")


def test_get_stage_config_returns_current_baseline():
    state = PipelineRuntimeState(_graph())
    assert state.get_stage_config("a") == {"multiplier": 2}


def test_get_stage_config_unknown_id_raises():
    state = PipelineRuntimeState(_graph())
    with pytest.raises(UnknownStageIdError):
        state.get_stage_config("does-not-exist")


def test_set_stage_config_merges_and_mutates(monkeypatch):
    import lyra.pipelines.state as state_module

    monkeypatch.setattr(state_module, "STAGE_REGISTRY", FAKE_REGISTRY)
    state = PipelineRuntimeState(_graph())

    new_config = state.set_stage_config("a", {"multiplier": 5})

    assert new_config == {"multiplier": 5}
    assert state.get_stage_config("a") == {"multiplier": 5}  # mutation persisted


def test_set_stage_config_invalid_rejects_mutation(monkeypatch):
    import lyra.pipelines.state as state_module

    monkeypatch.setattr(state_module, "STAGE_REGISTRY", FAKE_REGISTRY)
    state = PipelineRuntimeState(_graph())

    with pytest.raises(StageConfigValidationError):
        state.set_stage_config("a", {"not_a_real_field": 1})

    # rejected mutation must not have partially applied
    assert state.get_stage_config("a") == {"multiplier": 2}


def test_set_stage_config_unknown_id_raises():
    state = PipelineRuntimeState(_graph())
    with pytest.raises(UnknownStageIdError):
        state.set_stage_config("does-not-exist", {"multiplier": 1})
