"""Typed reranking stage wrapping WiQAS's RerankerManager.rerank_search_results(...).

Read-only adapter — nothing here touches WiQAS's own repo. See runners/
reranking_runner.py for the shim script that actually invokes WiQAS's code.

Input/output both use SearchResultModel, matching the exact dict shape
WiQAS's SearchResult.to_dict() produces and RerankerManager.rerank_search_
results() both takes and returns — this is what lets a pipeline graph wire
WiQASRetrievalStage's output directly into this stage's input with no
translation step.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import Field, ValidationError

from lyra.core.errors import StageOutputValidationError
from lyra.core.stage import Stage, StageConfig, StageInput, StageOutput
from lyra.core.subprocess_adapter import SubprocessTarget, run_subprocess_stage

from .common import (
    SearchResultModel,
    WiQASStageConfigMixin,
    default_wiqas_repo_root,
    default_wiqas_venv_python,
)

_RUNNER_SCRIPT = Path(__file__).parent / "runners" / "reranking_runner.py"


class WiQASRerankConfig(StageConfig, WiQASStageConfigMixin):
    wiqas_repo_root: Path = Field(default_factory=default_wiqas_repo_root)
    wiqas_venv_python: Path = Field(default_factory=default_wiqas_venv_python)

    top_k: int | None = None  # None => WiQAS's own RerankerConfig default

    # The cross-encoder model may need a cold-cache download on first use
    # (see reranking_runner.py) — give this stage a longer default timeout
    # than retrieval's.
    timeout_s: float = 180.0


class WiQASRerankInput(StageInput):
    query: str
    search_results: list[SearchResultModel]
    top_k: int | None = None  # optional per-call override of config.top_k


class WiQASRerankOutput(StageOutput):
    results: list[SearchResultModel]


class WiQASRerankStage(Stage[WiQASRerankConfig, WiQASRerankInput, WiQASRerankOutput]):
    stage_type = "wiqas.reranking"

    def run(self, stage_input: WiQASRerankInput) -> WiQASRerankOutput:
        target = SubprocessTarget(
            interpreter=self.config.wiqas_venv_python,
            runner_script=_RUNNER_SCRIPT,
            cwd=self.config.wiqas_repo_root,
            timeout_s=self.config.timeout_s,
        )
        top_k = stage_input.top_k if stage_input.top_k is not None else self.config.top_k
        payload = {
            "query": stage_input.query,
            # by_alias=True: WiQAS's rerank_search_results() reads the
            # "id" key on input dicts, not "document_id" — see
            # SearchResultModel's docstring for the full mismatch.
            "search_results": [
                r.model_dump(mode="json", by_alias=True) for r in stage_input.search_results
            ],
            "top_k": top_k,
        }
        data = run_subprocess_stage(target, payload)
        try:
            return WiQASRerankOutput.model_validate(data)
        except ValidationError as e:
            # Same contract as WiQASRetrievalStage — see its run() for why.
            raise StageOutputValidationError(
                f"WiQAS reranking subprocess returned data that doesn't match "
                f"WiQASRerankOutput's schema: {e}"
            ) from e
