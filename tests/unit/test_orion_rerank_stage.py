"""Mocked unit tests for OrionRerankStage — subprocess boundary stubbed out."""

from __future__ import annotations

from pathlib import Path

import pytest

from lyra.adapters.orion import reranking as reranking_module
from lyra.adapters.orion.common import OrionSearchResultModel
from lyra.adapters.orion.reranking import (
    OrionRerankConfig,
    OrionRerankInput,
    OrionRerankStage,
)
from lyra.core.errors import StageOutputValidationError


@pytest.fixture
def config() -> OrionRerankConfig:
    return OrionRerankConfig(
        orion_repo_root=Path("D:/GitHub/Orion"),
        orion_venv_python=Path("D:/GitHub/Orion/.venv/Scripts/python.exe"),
        top_k=2,
    )


@pytest.fixture
def sample_results() -> list[OrionSearchResultModel]:
    return [
        OrionSearchResultModel(
            document_id="drylab.pdf_chunk_14",
            content="The launch of Drylab 3.0 will take place at the IBC in Amsterdam",
            metadata={"file_name": "drylab.pdf"},
            score=0.799,
            search_type="mmr_mmr",
        ),
        OrionSearchResultModel(
            document_id="drylab.pdf_chunk_15",
            content="We are now working eagerly and hard towards the US launch",
            metadata={"file_name": "drylab.pdf"},
            score=0.667,
            search_type="mmr_mmr",
        ),
    ]


def test_run_builds_expected_payload(monkeypatch, config, sample_results):
    captured = {}

    def fake_run_subprocess_stage(target, payload):
        captured["target"] = target
        captured["payload"] = payload
        return {"results": []}

    monkeypatch.setattr(reranking_module, "run_subprocess_stage", fake_run_subprocess_stage)

    stage = OrionRerankStage(config)
    stage.run(OrionRerankInput(query="what is Drylab 3.0?", search_results=sample_results))

    payload = captured["payload"]
    assert payload["query"] == "what is Drylab 3.0?"
    assert payload["top_k"] == 2  # from config default
    # by_alias=True: must use "id", the key Orion's own
    # rerank_search_results() actually reads on input.
    assert payload["search_results"][0]["id"] == "drylab.pdf_chunk_14"
    assert "document_id" not in payload["search_results"][0]


def test_input_top_k_overrides_config(monkeypatch, config, sample_results):
    captured = {}
    monkeypatch.setattr(
        reranking_module,
        "run_subprocess_stage",
        lambda target, payload: captured.update(payload) or {"results": []},
    )

    stage = OrionRerankStage(config)
    stage.run(OrionRerankInput(query="q", search_results=sample_results, top_k=1))

    assert captured["top_k"] == 1


def test_run_parses_output(monkeypatch, config, sample_results):
    # Real Orion shape: rerank_search_results()'s output dicts carry raw
    # cross-encoder logit scores (not 0-1 range) and omit "search_type".
    canned = {
        "results": [
            {
                "id": "drylab.pdf_chunk_14",
                "content": "The launch of Drylab 3.0 will take place at the IBC in Amsterdam",
                "metadata": {"file_name": "drylab.pdf", "rerank_score": 8.55},
                "score": 8.55,
            }
        ]
    }
    monkeypatch.setattr(reranking_module, "run_subprocess_stage", lambda target, payload: canned)

    stage = OrionRerankStage(config)
    out = stage.run(OrionRerankInput(query="q", search_results=sample_results))

    assert len(out.results) == 1
    assert out.results[0].document_id == "drylab.pdf_chunk_14"
    assert out.results[0].score == 8.55
    assert out.results[0].search_type is None


def test_malformed_output_raises_stage_output_validation_error(monkeypatch, config, sample_results):
    malformed = {"results": [{"content": "no id field here", "metadata": {}, "score": 0.5}]}
    monkeypatch.setattr(reranking_module, "run_subprocess_stage", lambda target, payload: malformed)

    stage = OrionRerankStage(config)
    with pytest.raises(StageOutputValidationError):
        stage.run(OrionRerankInput(query="q", search_results=sample_results))


def test_config_is_frozen():
    config = OrionRerankConfig(
        orion_repo_root=Path("D:/GitHub/Orion"),
        orion_venv_python=Path("D:/GitHub/Orion/.venv/Scripts/python.exe"),
    )
    with pytest.raises(Exception):
        config.top_k = 99  # type: ignore[misc]
