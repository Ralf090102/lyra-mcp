"""Mocked unit tests for WiQASRerankStage — subprocess boundary stubbed out.

Also proves the retrieval-output -> rerank-input SearchResultModel
round-trip, which is the concrete mechanism behind "reranking wires
directly from retrieval's output" in the pipeline graph.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from lyra.adapters.wiqas import reranking as reranking_module
from lyra.adapters.wiqas.common import SearchResultModel
from lyra.adapters.wiqas.reranking import (
    WiQASRerankConfig,
    WiQASRerankInput,
    WiQASRerankStage,
)
from lyra.core.errors import StageOutputValidationError


@pytest.fixture
def config() -> WiQASRerankConfig:
    return WiQASRerankConfig(
        wiqas_repo_root=Path("D:/GitHub/WiQAS"),
        wiqas_venv_python=Path("D:/GitHub/WiQAS/.venv/Scripts/python.exe"),
        top_k=5,
    )


@pytest.fixture
def sample_results() -> list[SearchResultModel]:
    return [
        SearchResultModel(
            document_id="doc-1",
            content="first candidate",
            metadata={"source_file": "a.json"},
            score=0.7,
            search_type="hybrid",
        ),
        SearchResultModel(
            document_id="doc-2",
            content="second candidate",
            metadata={"source_file": "b.json"},
            score=0.6,
            search_type="hybrid",
        ),
    ]


def test_run_builds_expected_payload(monkeypatch, config, sample_results):
    captured = {}

    def fake_run_subprocess_stage(target, payload):
        captured["target"] = target
        captured["payload"] = payload
        return {"results": []}

    monkeypatch.setattr(reranking_module, "run_subprocess_stage", fake_run_subprocess_stage)

    stage = WiQASRerankStage(config)
    stage.run(WiQASRerankInput(query="ano ang bayanihan?", search_results=sample_results))

    payload = captured["payload"]
    assert payload["query"] == "ano ang bayanihan?"
    assert payload["top_k"] == 5  # from config default, since input didn't override
    # Dumped by_alias=True: must use "id", the key WiQAS's own
    # rerank_search_results() actually reads on input (see
    # SearchResultModel's docstring for the real-source-verified mismatch).
    assert payload["search_results"] == [
        {
            "id": "doc-1",
            "content": "first candidate",
            "metadata": {"source_file": "a.json"},
            "score": 0.7,
            "search_type": "hybrid",
        },
        {
            "id": "doc-2",
            "content": "second candidate",
            "metadata": {"source_file": "b.json"},
            "score": 0.6,
            "search_type": "hybrid",
        },
    ]


def test_input_top_k_overrides_config(monkeypatch, config, sample_results):
    captured = {}
    monkeypatch.setattr(
        reranking_module,
        "run_subprocess_stage",
        lambda target, payload: captured.update(payload) or {"results": []},
    )

    stage = WiQASRerankStage(config)
    stage.run(WiQASRerankInput(query="q", search_results=sample_results, top_k=2))

    assert captured["top_k"] == 2  # input override wins over config's top_k=5


def test_run_parses_output(monkeypatch, config, sample_results):
    # Real WiQAS shape: rerank_search_results()'s output dicts carry only
    # id/content/metadata/score — no "search_type" key at all (confirmed
    # by reading src/retrieval/reranker.py directly), unlike retrieval's
    # output. SearchResultModel must parse this without a search_type key.
    canned = {
        "results": [
            {
                "id": "doc-2",
                "content": "second candidate",
                "metadata": {"source_file": "b.json", "rerank_score": 0.95},
                "score": 0.95,
            }
        ]
    }
    monkeypatch.setattr(reranking_module, "run_subprocess_stage", lambda target, payload: canned)

    stage = WiQASRerankStage(config)
    out = stage.run(WiQASRerankInput(query="q", search_results=sample_results))

    assert len(out.results) == 1
    assert out.results[0].document_id == "doc-2"
    assert out.results[0].score == 0.95
    assert out.results[0].search_type is None


def test_malformed_output_raises_stage_output_validation_error(monkeypatch, config, sample_results):
    # Same contract as WiQASRetrievalStage: a subprocess reporting ok=true
    # with data that doesn't match WiQASRerankOutput's schema must not
    # leak a raw pydantic.ValidationError past Stage.run()'s promised
    # StageError-only contract.
    malformed = {"results": [{"content": "no id field here", "metadata": {}, "score": 0.5}]}
    monkeypatch.setattr(reranking_module, "run_subprocess_stage", lambda target, payload: malformed)

    stage = WiQASRerankStage(config)
    with pytest.raises(StageOutputValidationError):
        stage.run(WiQASRerankInput(query="q", search_results=sample_results))


def test_config_is_frozen():
    # Regression test: WiQASRerankConfig combines StageConfig (frozen=True)
    # with WiQASStageConfigMixin via multiple inheritance — this was never
    # directly verified before, only assumed to inherit correctly.
    config = WiQASRerankConfig(
        wiqas_repo_root=Path("D:/GitHub/WiQAS"),
        wiqas_venv_python=Path("D:/GitHub/WiQAS/.venv/Scripts/python.exe"),
    )
    with pytest.raises(Exception):
        config.top_k = 99  # type: ignore[misc]
