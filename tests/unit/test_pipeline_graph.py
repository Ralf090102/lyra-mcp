"""Tests for PipelineGraph loading/validation, against the real Phase 1 graph."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from lyra.pipelines.graph import PipelineGraph

GRAPH_PATH = Path(__file__).parent.parent.parent / "src" / "lyra" / "graphs" / "wiqas_query_pipeline.json"
ORION_GRAPH_PATH = Path(__file__).parent.parent.parent / "src" / "lyra" / "graphs" / "orion_query_pipeline.json"


def test_loads_real_wiqas_graph():
    graph = PipelineGraph.load(GRAPH_PATH)

    assert graph.name == "wiqas_retrieve_then_rerank"
    assert [s.id for s in graph.stages] == ["retrieve", "rerank"]
    assert graph.stages[0].type == "wiqas.retrieval"
    assert graph.stages[1].type == "wiqas.reranking"
    assert graph.stages[0].config["k"] == 10
    assert graph.stages[1].config["top_k"] == 5
    assert graph.entrypoints == ["query"]
    assert graph.output is not None
    assert graph.output.stage == "rerank"
    assert graph.output.field == "results"


def test_wiring_connects_retrieve_output_to_rerank_input():
    graph = PipelineGraph.load(GRAPH_PATH)
    edge = next(e for e in graph.wiring if e.to.stage == "rerank" and e.to.field == "search_results")
    assert edge.from_.stage == "retrieve"
    assert edge.from_.field == "results"


def test_loads_real_orion_graph():
    # Phase 3: proves the pipeline-as-data format itself is
    # project-agnostic, not just coincidentally shaped for WiQAS.
    graph = PipelineGraph.load(ORION_GRAPH_PATH)

    assert graph.name == "orion_retrieve_then_rerank"
    assert [s.id for s in graph.stages] == ["retrieve", "rerank"]
    assert graph.stages[0].type == "orion.retrieval"
    assert graph.stages[1].type == "orion.reranking"
    assert graph.output is not None
    assert graph.output.stage == "rerank"
    assert graph.output.field == "results"


def test_wiring_to_unknown_stage_rejected():
    with pytest.raises(ValidationError, match="unknown stage id"):
        PipelineGraph.model_validate(
            {
                "name": "bad",
                "stages": [{"id": "a", "type": "dummy", "config": {}}],
                "wiring": [
                    {"from": {"external": "x"}, "to": {"stage": "does_not_exist", "field": "y"}}
                ],
            }
        )


def test_endpoint_cannot_set_both_stage_and_external():
    with pytest.raises(ValidationError, match="cannot set both"):
        PipelineGraph.model_validate(
            {
                "name": "bad",
                "stages": [],
                "wiring": [
                    {
                        "from": {"external": "x", "stage": "a", "field": "y"},
                        "to": {"external": "z"},
                    }
                ],
            }
        )


def test_endpoint_must_set_something():
    with pytest.raises(ValidationError, match="must set either"):
        PipelineGraph.model_validate(
            {
                "name": "bad",
                "stages": [],
                "wiring": [{"from": {}, "to": {"external": "z"}}],
            }
        )
