"""Phase 3's "prove the pattern generalizes" test.

Mirrors test_wiqas_live_pipeline.py exactly, against Orion instead —
loads the real pipeline-as-data graph, builds both Orion stages from its
config blocks, runs one real query through retrieval then reranking
against Orion's actual live install. The whole point of Phase 3 is that
this file should need essentially no new ideas beyond Phase 1's, just
Orion-specific names — if it did need new ideas, that would mean the
abstraction didn't actually generalize.

Opt-in only (`pytest -m integration`) — skipped by default and in CI when
ORION_REPO_ROOT / its venv aren't present, since this needs a real Orion
checkout with an already-ingested Chroma collection.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from lyra.adapters.orion.common import default_orion_repo_root, default_orion_venv_python
from lyra.adapters.orion.reranking import OrionRerankConfig, OrionRerankInput, OrionRerankStage
from lyra.adapters.orion.retrieval import (
    OrionRetrievalConfig,
    OrionRetrievalInput,
    OrionRetrievalStage,
)
from lyra.pipelines.graph import PipelineGraph

pytestmark = pytest.mark.integration

GRAPH_PATH = Path(__file__).parent.parent.parent / "src" / "lyra" / "graphs" / "orion_query_pipeline.json"

# Topically relevant to Orion's actual ingested corpus — confirmed by
# reading real chunk content directly from its Chroma sqlite database
# first (not invented blind, same discipline as WiQAS's "bayanihan"
# query). Orion's currently-ingested collection is a demo corpus
# (invoice samples + a "Drylab" film-industry investor newsletter);
# "Drylab 3.0" is a real, recurring, well-covered topic in it.
REAL_QUERY = "What is Drylab 3.0 and when will it launch?"


def _skip_if_orion_unavailable() -> None:
    repo_root = default_orion_repo_root()
    venv_python = default_orion_venv_python()
    if not repo_root.exists():
        pytest.skip(f"ORION_REPO_ROOT not found: {repo_root}")
    if not venv_python.exists():
        pytest.skip(f"Orion venv python not found: {venv_python}")


def test_retrieve_then_rerank_real_query():
    _skip_if_orion_unavailable()

    graph = PipelineGraph.load(GRAPH_PATH)
    retrieve_spec = next(s for s in graph.stages if s.id == "retrieve")
    rerank_spec = next(s for s in graph.stages if s.id == "rerank")

    retrieval_stage = OrionRetrievalStage(OrionRetrievalConfig(**retrieve_spec.config))
    rerank_stage = OrionRerankStage(OrionRerankConfig(**rerank_spec.config))

    retrieval_out = retrieval_stage.run(OrionRetrievalInput(query=REAL_QUERY))
    assert len(retrieval_out.results) > 0, "retrieval returned no results at all"
    for r in retrieval_out.results:
        assert r.content.strip() != ""
        assert isinstance(r.score, float)

    rerank_out = rerank_stage.run(
        OrionRerankInput(query=REAL_QUERY, search_results=retrieval_out.results)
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
            "rerank returned 0 results — Orion's reranker filters below "
            "score_threshold=0.0 by design; not necessarily a failure, "
            "worth eyeballing if it happens on a query expected to match."
        )
