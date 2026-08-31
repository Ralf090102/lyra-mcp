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

import time
from pathlib import Path

import pytest

from lyra.adapters.wiqas.common import default_wiqas_repo_root, default_wiqas_venv_python
from lyra.adapters.wiqas.reranking import WiQASRerankConfig, WiQASRerankInput, WiQASRerankStage
from lyra.adapters.wiqas.retrieval import (
    WiQASRetrievalConfig,
    WiQASRetrievalInput,
    WiQASRetrievalStage,
)
from lyra.core.worker_pool import debug_snapshot, shutdown_all_workers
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


def test_retrieval_worker_is_reused_and_is_meaningfully_faster_on_second_call():
    """The actual point of the persistent-worker rework: a second .run()
    call against the same stage config must reuse the SAME worker process
    (never respawn) and complete meaningfully faster than the first, cold
    call, since it skips WiQAS's own cold-start cost (BGE-M3 load + BM25
    rebuild over the full collection).

    Worker reuse (same PID across calls) held in every live run this
    session, with zero exceptions. The SPEEDUP MAGNITUDE showed real,
    unexplained variance across runs, honestly reported here rather than
    hidden behind a threshold tuned to the best case:
      - Isolated drivers (a bare WiQASRetriever() called 3x in one
        process; a Popen'd retrieval_runner.py driven directly, bypassing
        worker_pool.py) both showed a dramatic ~40-70x speedup (167-181s
        cold vs. 2.3-4.7s warm) on this exact WiQAS install.
      - The full pipeline (this stage -> run_subprocess_stage ->
        worker_pool.py, exactly what production MCP calls go through)
        showed a smaller but still real ~2.3x speedup twice in a row
        (191-199s cold vs. 81-86s warm) later in the same session, after
        several other heavy WiQAS cold-starts had already run — ruled out
        WiQAS's cross-lingual/Ollama path as the cause (forcing it off
        changed nothing); a targeted instrumented re-run to pin down the
        real cause was cut short by this environment killing long-running
        background processes after heavy session usage, so the exact
        cause (session-level resource pressure from repeated heavy
        WiQAS/BGE-M3 loads vs. something in worker_pool.py itself) is an
        open question, not a solved one.
    The threshold below is set to hold under BOTH observed regimes
    (satisfied by every data point above, including the worst case) rather
    than the best case, so this test stays meaningful without being
    fragile to whichever regime a given run lands in.
    """
    _skip_if_wiqas_unavailable()
    shutdown_all_workers()  # start from a clean pool so call 1 is genuinely cold

    graph = PipelineGraph.load(GRAPH_PATH)
    retrieve_spec = next(s for s in graph.stages if s.id == "retrieve")
    stage = WiQASRetrievalStage(WiQASRetrievalConfig(**retrieve_spec.config))

    t0 = time.monotonic()
    out1 = stage.run(WiQASRetrievalInput(query=REAL_QUERY))
    cold_s = time.monotonic() - t0
    assert len(out1.results) > 0
    pids_after_call1 = set(debug_snapshot().values())
    assert len(pids_after_call1) == 1, "expected exactly one worker after the first call"

    t0 = time.monotonic()
    out2 = stage.run(WiQASRetrievalInput(query="what is bayanihan?"))
    warm_s = time.monotonic() - t0
    assert len(out2.results) > 0
    pids_after_call2 = set(debug_snapshot().values())

    print(f"\ncold call: {cold_s:.1f}s, warm call: {warm_s:.1f}s")
    assert pids_after_call2 == pids_after_call1, "second call spawned a different worker instead of reusing one"
    assert warm_s < cold_s * 0.75, f"expected the warm call to be meaningfully faster (cold={cold_s:.1f}s, warm={warm_s:.1f}s)"
