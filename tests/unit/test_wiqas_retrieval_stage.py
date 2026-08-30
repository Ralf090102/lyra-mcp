"""Mocked unit tests for WiQASRetrievalStage — subprocess boundary stubbed out.

No real WiQAS venv needed: run_subprocess_stage is monkeypatched at the
point of use (lyra.adapters.wiqas.retrieval.run_subprocess_stage) to return
canned data, so these test payload construction and output parsing only.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from lyra.adapters.wiqas import retrieval as retrieval_module
from lyra.adapters.wiqas.retrieval import (
    WiQASRetrievalConfig,
    WiQASRetrievalInput,
    WiQASRetrievalStage,
)
from lyra.core.errors import StageOutputValidationError


@pytest.fixture
def config() -> WiQASRetrievalConfig:
    return WiQASRetrievalConfig(
        wiqas_repo_root=Path("D:/GitHub/WiQAS"),
        wiqas_venv_python=Path("D:/GitHub/WiQAS/.venv/Scripts/python.exe"),
        k=3,
    )


def test_run_builds_expected_payload(monkeypatch, config):
    captured = {}

    def fake_run_subprocess_stage(target, payload):
        captured["target"] = target
        captured["payload"] = payload
        return {"results": [], "timing": None}

    monkeypatch.setattr(retrieval_module, "run_subprocess_stage", fake_run_subprocess_stage)

    stage = WiQASRetrievalStage(config)
    stage.run(WiQASRetrievalInput(query="ano ang bayanihan?"))

    assert captured["payload"] == {
        "query_text": "ano ang bayanihan?",
        "k": 3,
        "search_type": "hybrid",
        "enable_reranking": False,
        "enable_mmr": True,
        "enable_cross_lingual": None,
        "enable_query_decomposition": False,
        "include_timing": False,
    }
    assert captured["target"].interpreter == config.wiqas_venv_python
    assert captured["target"].cwd == config.wiqas_repo_root


def test_run_parses_output(monkeypatch, config):
    canned = {
        "results": [
            {
                # Real WiQAS shape: SearchResult.to_dict() serializes
                # `document_id` under the JSON key "id".
                "id": "doc-1",
                "content": "some retrieved text",
                "metadata": {"source_file": "x.json"},
                "score": 0.87,
                "search_type": "hybrid",
            }
        ],
        "timing": {"total_ms": 123.4},
    }
    monkeypatch.setattr(retrieval_module, "run_subprocess_stage", lambda target, payload: canned)

    stage = WiQASRetrievalStage(config)
    out = stage.run(WiQASRetrievalInput(query="test"))

    assert len(out.results) == 1
    assert out.results[0].document_id == "doc-1"
    assert out.results[0].score == 0.87
    assert out.timing == {"total_ms": 123.4}


def test_malformed_output_raises_stage_output_validation_error(monkeypatch, config):
    # Stage.run()'s contract promises a StageError subclass on any
    # failure, never a bare exception — a subprocess reporting ok=true
    # with data that doesn't match WiQASRetrievalOutput's schema (here: a
    # result missing the required "id"/document_id key) must not leak a
    # raw pydantic.ValidationError past that contract.
    malformed = {"results": [{"content": "no id field here", "metadata": {}, "score": 0.5}]}
    monkeypatch.setattr(retrieval_module, "run_subprocess_stage", lambda target, payload: malformed)

    stage = WiQASRetrievalStage(config)
    with pytest.raises(StageOutputValidationError):
        stage.run(WiQASRetrievalInput(query="test"))
