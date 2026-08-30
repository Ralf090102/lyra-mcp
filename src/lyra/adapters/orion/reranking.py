"""Typed reranking stage wrapping Orion's RerankerManager.rerank_search_results(...).

Read-only adapter — nothing here touches Orion's own repo. See runners/
reranking_runner.py for the shim script that actually invokes Orion's code.

Input/output both use OrionSearchResultModel, matching the exact dict shape
Orion's SearchResult.to_dict() produces and RerankerManager.rerank_search_
results() both takes and returns — same mechanism as the WiQAS adapter,
confirmed by direct source read, not assumed from the pattern matching.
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

_RUNNER_SCRIPT = Path(__file__).parent / "runners" / "reranking_runner.py"


class OrionRerankConfig(StageConfig, OrionStageConfigMixin):
    orion_repo_root: Path = Field(default_factory=default_orion_repo_root)
    orion_venv_python: Path = Field(default_factory=default_orion_venv_python)

    top_k: int | None = None  # None => Orion's own RerankerConfig default

    # Confirmed live: cold cross-encoder load (ms-marco-MiniLM-L-6-v2,
    # small model) + rerank of 3 docs completed comfortably within this —
    # kept generous for first-run/cold-cache network variability, same as
    # the WiQAS reranking config's own margin above its observed timing.
    timeout_s: float = 90.0


class OrionRerankInput(StageInput):
    query: str
    search_results: list[OrionSearchResultModel]
    top_k: int | None = None  # optional per-call override of config.top_k


class OrionRerankOutput(StageOutput):
    results: list[OrionSearchResultModel]


class OrionRerankStage(Stage[OrionRerankConfig, OrionRerankInput, OrionRerankOutput]):
    stage_type = "orion.reranking"

    def run(self, stage_input: OrionRerankInput) -> OrionRerankOutput:
        target = SubprocessTarget(
            interpreter=self.config.orion_venv_python,
            runner_script=_RUNNER_SCRIPT,
            cwd=self.config.orion_repo_root,
            timeout_s=self.config.timeout_s,
        )
        top_k = stage_input.top_k if stage_input.top_k is not None else self.config.top_k
        payload = {
            "query": stage_input.query,
            # by_alias=True: Orion's rerank_search_results() reads the
            # "id" key on input dicts, not "document_id" — same mismatch
            # as WiQAS, see OrionSearchResultModel's docstring.
            "search_results": [
                r.model_dump(mode="json", by_alias=True) for r in stage_input.search_results
            ],
            "top_k": top_k,
        }
        data = run_subprocess_stage(target, payload)
        try:
            return OrionRerankOutput.model_validate(data)
        except ValidationError as e:
            raise StageOutputValidationError(
                f"Orion reranking subprocess returned data that doesn't match "
                f"OrionRerankOutput's schema: {e}"
            ) from e
