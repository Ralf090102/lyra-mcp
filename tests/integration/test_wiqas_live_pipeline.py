"""Phase 1's actual "prove the pattern holds" test.

Loads the real pipeline-as-data graph, builds both WiQAS stages from its
config blocks (proving the graph's data actually drives real stage
construction, without needing a full executor — that's Phase 2), and runs
one real query through retrieval then reranking against WiQAS's actual
live install.

Opt-in only (`pytest -m integration`) — skipped by default and in CI when
WIQAS_REPO_ROOT / its venv aren't present, since this needs a real WiQAS
checkout with an already-ingested Chroma collection.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from lyra.adapters.wiqas.common import default_wiqas_repo_root, default_wiqas_venv_python
from lyra.adapters.wiqas.reranking import WiQASRerankConfig, WiQASRerankInput, WiQASRerankStage
from lyra.adapters.wiqas.retrieval import (
    WiQASRetrievalConfig,
    WiQASRetrievalInput,
    WiQASRetrievalStage,
)
from lyra.pipelines.graph import PipelineGraph

pytestmark = pytest.mark.integration

GRAPH_PATH = Path(__file__).parent.parent.parent / "src" / "lyra" / "graphs" / "wiqas_query_pipeline.json"

# Topically relevant to WiQAS's ingested corpus (Filipino culture/history
# literature) — "bayanihan" (communal mutual-aid spirit) is a well-known
# Filipino cultural concept and the same example query used in
# RAG-Audit-Offer.md and the mocked unit test fixtures, kept consistent
# here deliberately rather than invented blind.
REAL_QUERY = "ano ang bayanihan?"


def _skip_if_wiqas_unavailable() -> None:
    repo_root = default_wiqas_repo_root()
    venv_python = default_wiqas_venv_python()
    if not repo_root.exists():
        pytest.skip(f"WIQAS_REPO_ROOT not found: {repo_root}")
    if not venv_python.exists():
        pytest.skip(f"WiQAS venv python not found: {venv_python}")


def test_retrieve_then_rerank_real_query():
    _skip_if_wiqas_unavailable()

    graph = PipelineGraph.load(GRAPH_PATH)
    retrieve_spec = next(s for s in graph.stages if s.id == "retrieve")
    rerank_spec = next(s for s in graph.stages if s.id == "rerank")

    retrieval_stage = WiQASRetrievalStage(WiQASRetrievalConfig(**retrieve_spec.config))
    rerank_stage = WiQASRerankStage(WiQASRerankConfig(**rerank_spec.config))

    retrieval_out = retrieval_stage.run(WiQASRetrievalInput(query=REAL_QUERY))
    assert len(retrieval_out.results) > 0, "retrieval returned no results at all"
    for r in retrieval_out.results:
        assert r.content.strip() != ""
        assert isinstance(r.score, float)

    rerank_out = rerank_stage.run(
        WiQASRerankInput(query=REAL_QUERY, search_results=retrieval_out.results)
    )

    top_k = rerank_spec.config.get("top_k")
    if top_k is not None:
        assert len(rerank_out.results) <= top_k

    retrieved_ids = {r.document_id for r in retrieval_out.results}
    reranked_ids = [r.document_id for r in rerank_out.results]
    assert set(reranked_ids).issubset(retrieved_ids), (
        "reranked results include a document_id that wasn't in the retrieved set"
    )

    scores = [r.score for r in rerank_out.results]
    assert scores == sorted(scores, reverse=True), "reranked results aren't sorted by descending score"

    # Human sanity-check summary.
    print(f"\nquery: {REAL_QUERY!r}")
    if retrieval_out.results:
        top_retrieved = retrieval_out.results[0]
        print(f"top retrieved  (score={top_retrieved.score:.3f}): {top_retrieved.content[:120]!r}")
    if rerank_out.results:
        top_reranked = rerank_out.results[0]
        print(f"top reranked   (score={top_reranked.score:.3f}): {top_reranked.content[:120]!r}")
    else:
        print(
            "rerank returned 0 results — WiQAS's reranker filters below "
            "score_threshold=0.5 by design; not necessarily a failure, "
            "worth eyeballing if it happens on a query expected to match."
        )
