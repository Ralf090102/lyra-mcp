"""Typed retrieval stage wrapping Orion's OrionRetriever.query(...).

Read-only adapter — nothing here touches Orion's own repo. See runners/
retrieval_runner.py for the shim script that actually invokes Orion's code,
run as a subprocess under Orion's own venv (see
src/lyra/core/subprocess_adapter.py for why).
"""

from __future__ import annotations

from pathlib import Path

from pydantic import Field, ValidationError

from lyra.core.errors import StageOutputValidationError
from lyra.core.stage import Stage, StageConfig, StageInput, StageOutput
from lyra.core.subprocess_adapter import SubprocessTarget, run_subprocess_stage

from .common import (
    OrionSearchResultModel,
    OrionStageConfigMixin,
    default_orion_repo_root,
    default_orion_venv_python,
)

_RUNNER_SCRIPT = Path(__file__).parent / "runners" / "retrieval_runner.py"


class OrionRetrievalConfig(StageConfig, OrionStageConfigMixin):
    orion_repo_root: Path = Field(default_factory=default_orion_repo_root)
    orion_venv_python: Path = Field(default_factory=default_orion_venv_python)

    k: int = 5
    search_type: str = "hybrid"  # "semantic" | "hybrid"
    enable_mmr: bool = True
    # Deliberately off by default: Lyra's own separate OrionRerankStage
    # owns reranking, same convention as the WiQAS adapter.
    enable_reranking: bool = False
    return_timing: bool = False

    # Confirmed live: a cold retrieval call (embedding-model load + BM25
    # index over the ~232-document collection) completed in ~8s — far
    # faster than WiQAS's ~1M-document collection. Kept generous anyway
    # for first-run/cold-cache network variability.
    timeout_s: float = 90.0


class OrionRetrievalInput(StageInput):
    query: str


class OrionRetrievalOutput(StageOutput):
    results: list[OrionSearchResultModel]
    timing: dict | None = None


class OrionRetrievalStage(Stage[OrionRetrievalConfig, OrionRetrievalInput, OrionRetrievalOutput]):
    stage_type = "orion.retrieval"

    def run(self, stage_input: OrionRetrievalInput) -> OrionRetrievalOutput:
        target = SubprocessTarget(
            interpreter=self.config.orion_venv_python,
            runner_script=_RUNNER_SCRIPT,
            cwd=self.config.orion_repo_root,
            timeout_s=self.config.timeout_s,
        )
        payload = {
            "query_text": stage_input.query,
            "k": self.config.k,
            "search_type": self.config.search_type,
            "enable_reranking": self.config.enable_reranking,
            "enable_mmr": self.config.enable_mmr,
            "return_timing": self.config.return_timing,
        }
        data = run_subprocess_stage(target, payload)
        try:
            return OrionRetrievalOutput.model_validate(data)
        except ValidationError as e:
            raise StageOutputValidationError(
                f"Orion retrieval subprocess returned data that doesn't match "
                f"OrionRetrievalOutput's schema: {e}"
            ) from e
