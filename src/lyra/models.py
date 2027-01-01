"""The data that stages, connectors, the engine and the MCP server exchange."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

StageKind = Literal["retrieve", "rerank", "generate", "evaluate"]

# Canonical inputs per kind: name -> whether the kind requires it.
KIND_INPUTS: dict[str, dict[str, bool]] = {
    "retrieve": {"query": True},
    "rerank": {"query": True, "documents": True},
    "generate": {"query": True, "documents": False},
    "evaluate": {"query": False, "answer": True, "reference": False, "documents": False},
}
# The canonical field each kind must return.
KIND_RETURNS: dict[str, str] = {
    "retrieve": "documents",
    "rerank": "documents",
    "generate": "answer",
    "evaluate": "scores",
}


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Document(_Model):
    id: str
    content: str
    score: float | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class Param(_Model):
    """One parameter of the target's function."""

    name: str
    type: str | None = None  # the annotation as text; informs, isn't enforced
    required: bool
    default: Any = None  # JSON-safe
    bound_to: str | None = None  # the canonical input mapped onto it


class StageDescription(_Model):
    params: list[Param] = Field(default_factory=list)
    accepts_extra: bool = False
    doc: str | None = None  # the function's docstring, cut when it is long


class Mapping(_Model):
    """Where in a target's result each canonical field sits. None: not set."""

    documents: str | None = None
    id: str | None = None
    content: str | None = None
    score: str | None = None
    metadata: str | None = None
    answer: str | None = None
    scores: str | None = None
    # Never detected. It is left out where it isn't set, so that a stage's definition is the one Lyra 0.3 wrote.
    given: str | None = Field(default=None, exclude_if=lambda path: path is None)


class StageOutput(_Model):
    """What a connector returns for one call."""

    documents: list[Document] | None = None
    answer: str | None = None
    given: list[str] | None = None  # what the model had in front of it, if the manifest says where that is
    scores: dict[str, float | None] | None = None
    mapping: Mapping = Field(default_factory=Mapping)
    seconds: float  # from sending the request to its reply
    waited: float = 0.0  # waiting for a busy worker, not part of `seconds`
    cold: bool
    warnings: list[str] = Field(default_factory=list)
