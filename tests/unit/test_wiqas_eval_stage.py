"""Mocked unit tests for WiQASEvalStage — subprocess boundary stubbed out.

No real WiQAS venv or Ollama needed: run_subprocess_stage is monkeypatched
at the point of use, so these test payload construction and output parsing
only — matching every other stage's test file exactly.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from lyra.adapters.wiqas import eval as eval_module
from lyra.adapters.wiqas.eval import WiQASEvalConfig, WiQASEvalInput, WiQASEvalStage
from lyra.core.errors import StageOutputValidationError


@pytest.fixture
def config() -> WiQASEvalConfig:
    return WiQASEvalConfig(
        wiqas_repo_root=Path("D:/GitHub/WiQAS"),
        wiqas_venv_python=Path("D:/GitHub/WiQAS/.venv/Scripts/python.exe"),
    )


def test_run_builds_expected_payload(monkeypatch, config):
    captured = {}

    def fake_run_subprocess_stage(target, payload):
        captured["target"] = target
        captured["payload"] = payload
        return {
            "question": "q",
            "faithfulness": None,
            "answer_correctness": None,
            "context_recall": None,
            "context_precision": None,
            "answer_relevancy": None,
            "answer_similarity": 0.5,
            "overall_score": 0.5,
            "metadata": None,
            "evaluation_time": 0.1,
            "model_used": "mistral:latest",
        }

    monkeypatch.setattr(eval_module, "run_subprocess_stage", fake_run_subprocess_stage)

    stage = WiQASEvalStage(config)
    stage.run(
        WiQASEvalInput(
            question="Ano ang bayanihan?",
            ground_truth="Ang bayanihan ay pagtutulungan.",
            answer="Bayanihan is communal cooperation.",
            contexts=["Kaugaliang Pilipino Bayanihan..."],
        )
    )

    assert captured["payload"] == {
        "question": "Ano ang bayanihan?",
        "ground_truth": "Ang bayanihan ay pagtutulungan.",
        "answer": "Bayanihan is communal cooperation.",
        "contexts": ["Kaugaliang Pilipino Bayanihan..."],
        "model_name": "mistral:latest",
        "use_all_metrics": False,
    }
    assert captured["target"].interpreter == config.wiqas_venv_python
    assert captured["target"].cwd == config.wiqas_repo_root


def test_run_parses_output(monkeypatch, config):
    # Real WiQAS shape, confirmed live: dataclasses.asdict() — JSON keys
    # equal Python attribute names exactly, no aliasing needed (unlike
    # retrieval/reranking's document_id/"id" mismatch).
    canned = {
        "question": "Ano ang bayanihan?",
        "faithfulness": None,
        "answer_correctness": None,
        "context_recall": None,
        "context_precision": None,
        "answer_relevancy": None,
        "answer_similarity": 0.6973673401805842,
        "overall_score": 0.6973673401805842,
        "metadata": None,
        "evaluation_time": 0.21290993690490723,
        "model_used": "mistral:latest",
    }
    monkeypatch.setattr(eval_module, "run_subprocess_stage", lambda target, payload: canned)

    stage = WiQASEvalStage(config)
    out = stage.run(
        WiQASEvalInput(
            question="Ano ang bayanihan?",
            ground_truth="gt",
            answer="a",
            contexts=[],
        )
    )

    assert out.answer_similarity == pytest.approx(0.6973673401805842)
    assert out.overall_score == pytest.approx(0.6973673401805842)
    assert out.faithfulness is None
    assert out.model_used == "mistral:latest"


def test_malformed_output_raises_stage_output_validation_error(monkeypatch, config):
    malformed = {"question": "q"}  # missing required overall_score
    monkeypatch.setattr(eval_module, "run_subprocess_stage", lambda target, payload: malformed)

    stage = WiQASEvalStage(config)
    with pytest.raises(StageOutputValidationError):
        stage.run(WiQASEvalInput(question="q", ground_truth="gt", answer="a", contexts=[]))


def test_config_is_frozen():
    config = WiQASEvalConfig(
        wiqas_repo_root=Path("D:/GitHub/WiQAS"),
        wiqas_venv_python=Path("D:/GitHub/WiQAS/.venv/Scripts/python.exe"),
    )
    with pytest.raises(Exception):
        config.model_name = "other"  # type: ignore[misc]
