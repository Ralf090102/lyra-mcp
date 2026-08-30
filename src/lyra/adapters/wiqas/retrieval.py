"""Typed retrieval stage wrapping WiQAS's WiQASRetriever.query(...).

Read-only adapter — nothing here touches WiQAS's own repo. See runners/
retrieval_runner.py for the shim script that actually invokes WiQAS's code,
run as a subprocess under WiQAS's own venv (see
src/lyra/core/subprocess_adapter.py for why).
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

_RUNNER_SCRIPT = Path(__file__).parent / "runners" / "retrieval_runner.py"


class WiQASRetrievalConfig(StageConfig, WiQASStageConfigMixin):
    wiqas_repo_root: Path = Field(default_factory=default_wiqas_repo_root)
    wiqas_venv_python: Path = Field(default_factory=default_wiqas_venv_python)

    k: int = 5
    search_type: str = "hybrid"  # "semantic" | "hybrid"
    enable_mmr: bool = True
    # Deliberately off by default: Lyra's own separate WiQASRerankStage
    # owns reranking, so the two stage types stay cleanly separable
    # instead of retrieval silently doing both jobs.
    enable_reranking: bool = False
    enable_cross_lingual: bool | None = None
    enable_query_decomposition: bool = False
    include_timing: bool = False

    # Confirmed live: a cold retrieval call (BGE-M3 load, BM25 rebuild
    # over the full ~1M-document collection, plus cross-lingual/query-
    # decomposition network calls) comfortably exceeds the base
    # WiQASStageConfigMixin default of 120s. Retrieval's own default is
    # bumped higher than that base default here.
    timeout_s: float = 300.0


class WiQASRetrievalInput(StageInput):
    query: str


class WiQASRetrievalOutput(StageOutput):
    results: list[SearchResultModel]
    timing: dict | None = None


class WiQASRetrievalStage(Stage[WiQASRetrievalConfig, WiQASRetrievalInput, WiQASRetrievalOutput]):
    stage_type = "wiqas.retrieval"

    def run(self, stage_input: WiQASRetrievalInput) -> WiQASRetrievalOutput:
        target = SubprocessTarget(
            interpreter=self.config.wiqas_venv_python,
            runner_script=_RUNNER_SCRIPT,
            cwd=self.config.wiqas_repo_root,
            timeout_s=self.config.timeout_s,
        )
        payload = {
            "query_text": stage_input.query,
            "k": self.config.k,
            "search_type": self.config.search_type,
            "enable_reranking": self.config.enable_reranking,
            "enable_mmr": self.config.enable_mmr,
            "enable_cross_lingual": self.config.enable_cross_lingual,
            "enable_query_decomposition": self.config.enable_query_decomposition,
            "include_timing": self.config.include_timing,
        }
        data = run_subprocess_stage(target, payload)
        try:
            return WiQASRetrievalOutput.model_validate(data)
        except ValidationError as e:
            # Stage.run()'s contract promises a StageError subclass on any
            # failure — a subprocess reporting ok=true with data that
            # doesn't match our schema must not leak a raw pydantic error.
            raise StageOutputValidationError(
                f"WiQAS retrieval subprocess returned data that doesn't match "
                f"WiQASRetrievalOutput's schema: {e}"
            ) from e
