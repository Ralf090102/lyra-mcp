"""Stage-type -> concrete classes lookup.

Hand-maintained dict literal, deliberately — no plugin/entry-point
scanning, matching the project's existing explicit-import style (every
__init__.py in this repo is empty). Zero knowledge of pipelines/graph or
MCP: this module only knows about stage_type strings and the four classes
each one maps to.

Stage-type-agnostic in shape — a future Orion stage (Phase 3) registers by
adding an entry here (or a second dict merged in), with no change needed
to anything that consumes this registry (pipelines/executor.py,
pipelines/state.py, the MCP tool layer).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from lyra.adapters.wiqas.reranking import (
    WiQASRerankConfig,
    WiQASRerankInput,
    WiQASRerankOutput,
    WiQASRerankStage,
)
from lyra.adapters.wiqas.retrieval import (
    WiQASRetrievalConfig,
    WiQASRetrievalInput,
    WiQASRetrievalOutput,
    WiQASRetrievalStage,
)
from lyra.core.errors import UnknownStageTypeError
from lyra.core.stage import Stage, StageConfig, StageInput, StageOutput


@dataclass(frozen=True)
class StageRegistryEntry:
    stage_type: str
    stage_class: type[Stage]
    config_class: type[StageConfig]
    input_class: type[StageInput]
    output_class: type[StageOutput]


STAGE_REGISTRY: dict[str, StageRegistryEntry] = {
    "wiqas.retrieval": StageRegistryEntry(
        stage_type="wiqas.retrieval",
        stage_class=WiQASRetrievalStage,
        config_class=WiQASRetrievalConfig,
        input_class=WiQASRetrievalInput,
        output_class=WiQASRetrievalOutput,
    ),
    "wiqas.reranking": StageRegistryEntry(
        stage_type="wiqas.reranking",
        stage_class=WiQASRerankStage,
        config_class=WiQASRerankConfig,
        input_class=WiQASRerankInput,
        output_class=WiQASRerankOutput,
    ),
}


def get_entry(
    stage_type: str, registry: Mapping[str, StageRegistryEntry] = STAGE_REGISTRY
) -> StageRegistryEntry:
    """Look up a stage_type string. Raises UnknownStageTypeError, listing
    every known type, if not found — an agent hitting this should be able
    to self-correct from the error message alone."""
    try:
        return registry[stage_type]
    except KeyError:
        known = ", ".join(sorted(registry.keys()))
        raise UnknownStageTypeError(
            f"Unknown stage type {stage_type!r}. Known types: {known}"
        ) from None


def build_stage(
    stage_type: str, config: dict, registry: Mapping[str, StageRegistryEntry] = STAGE_REGISTRY
) -> Stage:
    """Look up stage_type, validate `config` against its ConfigClass, and
    construct the concrete Stage instance.

    Raises UnknownStageTypeError (via get_entry) if stage_type isn't
    registered. Lets a pydantic ValidationError from an invalid config
    propagate as-is — this is a thin, honest wrapper around pydantic's own
    validation; callers that need a StageConfigValidationError instead
    (state.py, executor.py) are responsible for that translation, since
    only they know whether the invalid config came from a set_stage_config
    call, a run_stage config_override, or a graph file itself.
    """
    entry = get_entry(stage_type, registry)
    validated_config = entry.config_class.model_validate(config)
    return entry.stage_class(validated_config)
