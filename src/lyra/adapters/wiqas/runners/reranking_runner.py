"""Runner shim: WiQAS reranking.

Invoked as:
    <WiQAS venv python> reranking_runner.py

with cwd == WiQAS repo root (the caller's responsibility — see
src/lyra/core/subprocess_adapter.py — not this script's), for consistency
with retrieval_runner.py even though reranking itself doesn't depend on
any relative-path config (no live DB, just cached cross-encoder weights).

This script is stdlib-only (no pydantic, no lyra import) — it's executed by
WiQAS's own interpreter, not Lyra's.

Persistent-worker shape: setup() constructs RerankerManager() once per
worker lifetime — its cross-encoder (BAAI/bge-reranker-v2-m3) still "loads
lazily on first use" (per its own docstring), so the worker's first
request pays that cost once, and every later request against the same
worker reuses the already-loaded model.

Request payload:
    {
      "query": str,
      "search_results": [<dict in SearchResult.to_dict() shape>, ...],
      "top_k": int | null
    }

Response data: {"results": [<dict in SearchResult.to_dict() shape>, ...]}

See src/lyra/core/worker_pool.py's module docstring for the full
persistent-worker wire protocol and process-lifecycle contract this must
satisfy.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Relies on the caller having set cwd=<WiQAS repo root> — see
# retrieval_runner.py's docstring for why this matters there; kept here
# too for consistency across all WiQAS runner scripts.
sys.path.insert(0, str(Path.cwd()))

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "_shared"))
from runner_loop import run_worker_loop  # noqa: E402


def setup():
    from src.retrieval.reranker import RerankerManager

    return RerankerManager()


def handle(reranker, args: dict) -> dict:
    reranked = reranker.rerank_search_results(
        query=args["query"],
        search_results=args["search_results"],
        top_k=args.get("top_k"),
    )
    return {"results": reranked}


if __name__ == "__main__":
    sys.exit(run_worker_loop(setup, handle))
