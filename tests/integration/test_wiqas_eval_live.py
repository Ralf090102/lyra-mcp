"""Eval stage's "prove the pattern extends to a live-LLM-dependent stage
type" test.

Unlike retrieval/reranking, WiQASEvalStage isn't wired into
wiqas_query_pipeline.json — eval needs a *generated* answer, which no
existing stage produces (no generate stage exists yet); forcing it into a
graph today would be artificial. This test builds the stage directly, the
same way retrieval/reranking were first proven in Phase 1 before Phase 2's
MCP layer existed.

Opt-in only (`pytest -m integration`) — skipped by default and in CI when
WIQAS_REPO_ROOT / its venv aren't present. Also needs a running Ollama
server with the configured chat model (default "mistral:latest") and
"nomic-embed-text" both pulled — a real, hard live dependency confirmed by
reading WiQAS's own ragas_fixed.py directly, unlike retrieval/reranking.
"""

from __future__ import annotations

import pytest

from lyra.adapters.wiqas.common import default_wiqas_repo_root, default_wiqas_venv_python
from lyra.adapters.wiqas.eval import WiQASEvalConfig, WiQASEvalInput, WiQASEvalStage

pytestmark = pytest.mark.integration

# Same content-grounded discipline as every other live query in this
# project: ground_truth and answer are deliberately phrased differently
# (Filipino vs. English paraphrase) so a real, discriminating similarity
# score comes back, not a trivial 1.0 or 0.0.
QUESTION = "Ano ang bayanihan?"
GROUND_TRUTH = (
    "Ang bayanihan ay ang diwa ng pagtutulungan at pakikiisa ng mga Pilipino, "
    "lalo na sa mga kapitbahay, upang tulungan ang isa't isa sa oras ng pangangailangan."
)
ANSWER = (
    "Bayanihan is the Filipino spirit of communal unity and cooperation, where "
    "neighbors help each other especially during times of need, such as moving a house together."
)
CONTEXTS = [
    "Kaugaliang Pilipino Bayanihan Nabuo ang Bayanihan sa mga samahan ng mga "
    "magkakapitbahay na nagtutulungan kahit kailan o saan man kailanganin ng tulong."
]


def _skip_if_wiqas_unavailable() -> None:
    repo_root = default_wiqas_repo_root()
    venv_python = default_wiqas_venv_python()
    if not repo_root.exists():
        pytest.skip(f"WIQAS_REPO_ROOT not found: {repo_root}")
    if not venv_python.exists():
        pytest.skip(f"WiQAS venv python not found: {venv_python}")


def test_answer_similarity_real_query():
    _skip_if_wiqas_unavailable()

    stage = WiQASEvalStage(
        WiQASEvalConfig(
            wiqas_repo_root=default_wiqas_repo_root(),
            wiqas_venv_python=default_wiqas_venv_python(),
        )
    )
    out = stage.run(
        WiQASEvalInput(
            question=QUESTION,
            ground_truth=GROUND_TRUTH,
            answer=ANSWER,
            contexts=CONTEXTS,
        )
    )

    assert out.answer_similarity is not None, "answer_similarity should be populated in narrow-scope mode"
    # A real, discriminating score: high (same meaning) but not 1.0
    # (deliberately different phrasing/language) or near 0 (they really
    # are semantically close).
    assert 0.3 < out.answer_similarity < 1.0, f"unexpected similarity score: {out.answer_similarity}"
    assert out.overall_score == pytest.approx(out.answer_similarity)
    # Narrow scope: the other five metrics weren't requested, confirming
    # use_all_metrics=False actually limits what gets computed.
    assert out.faithfulness is None
    assert out.context_precision is None
    assert out.model_used == "mistral:latest"

    print(f"\nquestion: {QUESTION!r}")
    print(f"answer_similarity: {out.answer_similarity:.4f}")
    print(f"evaluation_time: {out.evaluation_time:.3f}s")
