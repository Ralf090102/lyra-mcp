"""Typed eval stage wrapping WiQAS's RAGAS answer_similarity metric.

Read-only adapter — nothing here touches WiQAS's own repo. See runners/
eval_runner.py for the shim script that actually invokes WiQAS's code.

Unlike retrieval/reranking, this stage has a real live dependency: WiQAS's
own ragas_fixed.py::setup_ollama_for_ragas() makes a real chat-completion
call to Ollama to test connectivity, unconditionally — even in the
answer_similarity-only mode this stage defaults to, where that chat model
is never actually used for scoring (answer_similarity is embeddings-only).
Confirmed live: a running Ollama server with the configured chat model
(default "mistral:latest") and "nomic-embed-text" both pulled is a hard
precondition. Narrow scope, deliberately: the documented entrypoint
(ragas_eval.py) is confirmed broken (missing imports, raises NameError at
call time); ragas_fixed.py's own default — answer_similarity only — is,
per its own code comment, "the only one that works reliably." Full
multi-metric mode (use_all_metrics=True) is exposed but WiQAS's own code
warns it may time out.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import Field, ValidationError

from lyra.core.errors import StageOutputValidationError
from lyra.core.stage import Stage, StageConfig, StageInput, StageOutput
from lyra.core.subprocess_adapter import SubprocessTarget, run_subprocess_stage

from .common import (
    WiQASStageConfigMixin,
    default_wiqas_repo_root,
    default_wiqas_venv_python,
)

_RUNNER_SCRIPT = Path(__file__).parent / "runners" / "eval_runner.py"


class WiQASEvalConfig(StageConfig, WiQASStageConfigMixin):
    wiqas_repo_root: Path = Field(default_factory=default_wiqas_repo_root)
    wiqas_venv_python: Path = Field(default_factory=default_wiqas_venv_python)

    # The chat model for setup's connectivity test — not used for
    # answer_similarity scoring itself, but WiQAS's own
    # setup_ollama_for_ragas() tests it unconditionally regardless of
    # which metrics are requested. Must be an Ollama model actually
    # pulled on this machine ("mistral:latest" confirmed available and
    # already used elsewhere in WiQAS's own retrieval config).
    model_name: str = "mistral:latest"

    # WiQAS's own default. True attempts all 6 RAGAS metrics
    # (faithfulness, context precision/recall, answer relevancy/
    # correctness, answer similarity) — WiQAS's own code comment warns
    # this "may timeout on some".
    use_all_metrics: bool = False

    # Confirmed live: a real answer_similarity call (connectivity test +
    # scoring) completed in ~12s. Kept generous for cold-cache/first-run
    # variability, matching every other adapter's margin-above-observed
    # convention.
    timeout_s: float = 120.0


class WiQASEvalInput(StageInput):
    question: str
    ground_truth: str
    answer: str
    contexts: list[str] = Field(default_factory=list)


class WiQASEvalOutput(StageOutput):
    question: str
    faithfulness: float | None = None
    answer_correctness: float | None = None
    context_recall: float | None = None
    context_precision: float | None = None
    answer_relevancy: float | None = None
    answer_similarity: float | None = None
    overall_score: float
    metadata: dict | None = None
    evaluation_time: float = 0.0
    model_used: str = ""


class WiQASEvalStage(Stage[WiQASEvalConfig, WiQASEvalInput, WiQASEvalOutput]):
    stage_type = "wiqas.eval"

    def run(self, stage_input: WiQASEvalInput) -> WiQASEvalOutput:
        target = SubprocessTarget(
            interpreter=self.config.wiqas_venv_python,
            runner_script=_RUNNER_SCRIPT,
            cwd=self.config.wiqas_repo_root,
            timeout_s=self.config.timeout_s,
        )
        payload = {
            "question": stage_input.question,
            "ground_truth": stage_input.ground_truth,
            "answer": stage_input.answer,
            "contexts": stage_input.contexts,
            "model_name": self.config.model_name,
            "use_all_metrics": self.config.use_all_metrics,
        }
        data = run_subprocess_stage(target, payload)
        try:
            return WiQASEvalOutput.model_validate(data)
        except ValidationError as e:
            raise StageOutputValidationError(
                f"WiQAS eval subprocess returned data that doesn't match "
                f"WiQASEvalOutput's schema: {e}"
            ) from e
