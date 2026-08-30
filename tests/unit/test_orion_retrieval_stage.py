"""Mocked unit tests for OrionRetrievalStage — subprocess boundary stubbed out.

No real Orion venv needed: run_subprocess_stage is monkeypatched at the
point of use (lyra.adapters.orion.retrieval.run_subprocess_stage) to return
canned data, so these test payload construction and output parsing only.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from lyra.adapters.orion import retrieval as retrieval_module
from lyra.adapters.orion.retrieval import (
    OrionRetrievalConfig,
    OrionRetrievalInput,
    OrionRetrievalStage,
)
from lyra.core.errors import StageOutputValidationError


@pytest.fixture
def config() -> OrionRetrievalConfig:
    return OrionRetrievalConfig(
        orion_repo_root=Path("D:/GitHub/Orion"),
        orion_venv_python=Path("D:/GitHub/Orion/.venv/Scripts/python.exe"),
        k=3,
    )


def test_run_builds_expected_payload(monkeypatch, config):
    captured = {}

    def fake_run_subprocess_stage(target, payload):
        captured["target"] = target
        captured["payload"] = payload
        return {"results": [], "timing": None}

    monkeypatch.setattr(retrieval_module, "run_subprocess_stage", fake_run_subprocess_stage)

    stage = OrionRetrievalStage(config)
    stage.run(OrionRetrievalInput(query="what is Drylab 3.0?"))

    assert captured["payload"] == {
        "query_text": "what is Drylab 3.0?",
        "k": 3,
        "search_type": "hybrid",
        "enable_reranking": False,
        "enable_mmr": True,
        "return_timing": False,
    }
    assert captured["target"].interpreter == config.orion_venv_python
    assert captured["target"].cwd == config.orion_repo_root


def test_run_parses_output(monkeypatch, config):
    canned = {
        "results": [
            {
                # Real Orion shape: SearchResult.to_dict() serializes
                # `document_id` under the JSON key "id".
                "id": "drylab.pdf_chunk_14",
                "content": "The launch of Drylab 3.0 will take place at the IBC in Amsterdam",
                "metadata": {"file_name": "drylab.pdf"},
                "score": 0.799,
                "search_type": "mmr_mmr",
            }
        ],
        "timing": {"total_time": 4.6},
    }
    monkeypatch.setattr(retrieval_module, "run_subprocess_stage", lambda target, payload: canned)

    stage = OrionRetrievalStage(config)
    out = stage.run(OrionRetrievalInput(query="what is Drylab 3.0?"))

    assert len(out.results) == 1
    assert out.results[0].document_id == "drylab.pdf_chunk_14"
    assert out.results[0].score == 0.799
    assert out.timing == {"total_time": 4.6}


def test_malformed_output_raises_stage_output_validation_error(monkeypatch, config):
    malformed = {"results": [{"content": "no id field here", "metadata": {}, "score": 0.5}]}
    monkeypatch.setattr(retrieval_module, "run_subprocess_stage", lambda target, payload: malformed)

    stage = OrionRetrievalStage(config)
    with pytest.raises(StageOutputValidationError):
        stage.run(OrionRetrievalInput(query="test"))


def test_config_is_frozen():
    config = OrionRetrievalConfig(
        orion_repo_root=Path("D:/GitHub/Orion"),
        orion_venv_python=Path("D:/GitHub/Orion/.venv/Scripts/python.exe"),
    )
    with pytest.raises(Exception):
        config.k = 99  # type: ignore[misc]
