"""Base typed-stage framework.

A Stage wraps exactly one unit of RAG-pipeline work (retrieval, reranking,
generation, ...) behind a typed interface, regardless of *how* the work is
actually executed. Today's concrete stages (see src/lyra/adapters/wiqas/)
all implement this contract via a subprocess boundary into the target
project's own venv, but the contract itself doesn't assume that — an
in-process import or an HTTP call would be an equally valid implementation
of the same Stage.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar, Generic, TypeVar

from pydantic import BaseModel, ConfigDict


class StageConfig(BaseModel):
    """Base class for per-stage configuration.

    Immutable (frozen) — configs are constructed once and treated as value
    objects, since a pipeline graph loader hands the same config instance
    around. extra="forbid" so a typo'd config key fails loudly at
    construction rather than being silently ignored.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")


class StageInput(BaseModel):
    """Base class for a stage's typed input payload."""

    model_config = ConfigDict(extra="forbid")


class StageOutput(BaseModel):
    """Base class for a stage's typed output payload."""

    model_config = ConfigDict(extra="forbid")


TConfig = TypeVar("TConfig", bound=StageConfig)
TInput = TypeVar("TInput", bound=StageInput)
TOutput = TypeVar("TOutput", bound=StageOutput)


class Stage(ABC, Generic[TConfig, TInput, TOutput]):
    """Base contract for a pipeline stage.

    stage_type is a stable string id (e.g. "wiqas.retrieval") referenced by
    pipeline-as-data graphs (see src/lyra/pipelines/graph.py) — it's a
    string, not a Python type, so it can be serialized into JSON and later
    resolved by a stage registry (Phase 2) without importing every stage
    class up front.
    """

    stage_type: ClassVar[str]

    def __init__(self, config: TConfig) -> None:
        self.config = config

    @abstractmethod
    def run(self, stage_input: TInput) -> TOutput:
        """Execute the stage synchronously and return typed output.

        Implementations must raise a StageError subclass (see
        src/lyra/core/errors.py) on any failure, never a bare Exception, so
        callers can handle stage failures uniformly regardless of
        execution mechanism.
        """
        raise NotImplementedError
