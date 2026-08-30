"""Tests for the stage-type registry — fully known spec, no external unknowns."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from lyra.adapters.orion.retrieval import OrionRetrievalStage
from lyra.adapters.wiqas.reranking import WiQASRerankStage
from lyra.adapters.wiqas.retrieval import WiQASRetrievalStage
from lyra.core.errors import UnknownStageTypeError
from lyra.registry import STAGE_REGISTRY, build_stage, get_entry


def test_known_stage_types_present():
    assert "wiqas.retrieval" in STAGE_REGISTRY
    assert "wiqas.reranking" in STAGE_REGISTRY
    assert "wiqas.eval" in STAGE_REGISTRY
    assert "orion.retrieval" in STAGE_REGISTRY
    assert "orion.reranking" in STAGE_REGISTRY


def test_get_entry_returns_correct_orion_entry():
    entry = get_entry("orion.retrieval")
    assert entry.stage_type == "orion.retrieval"
    assert entry.stage_class is OrionRetrievalStage


def test_get_entry_returns_correct_entry():
    entry = get_entry("wiqas.retrieval")
    assert entry.stage_type == "wiqas.retrieval"
    assert entry.stage_class is WiQASRetrievalStage


def test_get_entry_unknown_type_raises_with_known_types_listed():
    with pytest.raises(UnknownStageTypeError) as exc_info:
        get_entry("nonexistent.stage")
    message = str(exc_info.value)
    assert "nonexistent.stage" in message
    assert "wiqas.retrieval" in message
    assert "wiqas.reranking" in message


def test_build_stage_constructs_correct_class_with_validated_config():
    stage = build_stage("wiqas.reranking", {"top_k": 7})
    assert isinstance(stage, WiQASRerankStage)
    assert stage.config.top_k == 7


def test_build_stage_unknown_type_raises():
    with pytest.raises(UnknownStageTypeError):
        build_stage("nonexistent.stage", {})


def test_build_stage_invalid_config_raises_pydantic_validation_error():
    # build_stage validates config against the entry's own ConfigClass —
    # a bad key should fail loudly (StageConfig is extra="forbid"), not
    # silently ignore it. Registry callers (state.py, executor.py) are
    # responsible for converting this into a StageConfigValidationError
    # where that distinction matters — the registry itself stays a thin,
    # honest wrapper around pydantic's own validation.
    with pytest.raises(ValidationError):
        build_stage("wiqas.reranking", {"not_a_real_field": 1})
