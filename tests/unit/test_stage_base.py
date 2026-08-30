"""Proves the Stage ABC contract with a trivial dummy stage."""

from __future__ import annotations

import pytest

from lyra.core.stage import Stage, StageConfig, StageInput, StageOutput


class DummyConfig(StageConfig):
    multiplier: int = 2


class DummyInput(StageInput):
    value: int


class DummyOutput(StageOutput):
    result: int


class DummyStage(Stage[DummyConfig, DummyInput, DummyOutput]):
    stage_type = "dummy"

    def run(self, stage_input: DummyInput) -> DummyOutput:
        return DummyOutput(result=stage_input.value * self.config.multiplier)


def test_cannot_instantiate_stage_directly():
    with pytest.raises(TypeError):
        Stage(DummyConfig())  # type: ignore[abstract]


def test_config_passed_through_and_run_works():
    stage = DummyStage(DummyConfig(multiplier=3))
    out = stage.run(DummyInput(value=5))
    assert out.result == 15


def test_config_is_frozen():
    config = DummyConfig(multiplier=3)
    with pytest.raises(Exception):
        config.multiplier = 4  # type: ignore[misc]


def test_input_output_reject_unknown_fields():
    with pytest.raises(Exception):
        DummyInput(value=1, extra_field="nope")  # type: ignore[call-arg]
    with pytest.raises(Exception):
        DummyOutput(result=1, extra_field="nope")  # type: ignore[call-arg]
