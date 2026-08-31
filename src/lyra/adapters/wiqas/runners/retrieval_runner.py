"""Runner shim: WiQAS retrieval.

Invoked as:
    <WiQAS venv python> retrieval_runner.py

with cwd == WiQAS repo root (the caller's responsibility — see
src/lyra/core/subprocess_adapter.py — not this script's) so WiQASConfig's
relative default paths (e.g. its Chroma persist directory) resolve the
same way they do when WiQAS runs itself.

This script is stdlib-only (no pydantic, no lyra import) — it's executed by
WiQAS's own interpreter, not Lyra's, so it must not depend on anything
outside the Python standard library plus whatever WiQAS itself provides.

Persistent-worker shape: setup() constructs WiQASRetriever() once per
worker lifetime (note: WiQASRetriever()'s __init__ is itself cheap —
confirmed live the real cold-start cost, BGE-M3 load + BM25 rebuild over
the full collection, happens lazily inside the first .query() call, not
construction — so the worker's first request still pays it once, and every
later request against the same worker reuses the already-initialized
components). handle() runs the actual per-request query.

Request payload (one per call, via adapters/_shared/runner_loop.py's loop):
    {
      "query_text": str,
      "k": int,
      "search_type": str,          # "semantic" | "hybrid"
      "enable_reranking": bool,
      "enable_mmr": bool,
      "enable_cross_lingual": bool | null,
      "enable_query_decomposition": bool,
      "include_timing": bool
    }

Response data: {"results": [<SearchResult.to_dict()>, ...], "timing": {...} | null}

See src/lyra/core/worker_pool.py's module docstring for the full
persistent-worker wire protocol and process-lifecycle contract this must
satisfy (id-tagged NDJSON, exactly one line per request/response, logs go
to stderr).
"""

from __future__ import annotations

import sys
from pathlib import Path

# Relies on the caller having set cwd=<WiQAS repo root> — that's what makes
# `from src.retrieval... import ...` resolve, since WiQAS's internal
# imports are rooted at its repo root, not at "src" itself.
sys.path.insert(0, str(Path.cwd()))

# runner_loop.py / shim_io.py are shared across all adapters
# (project-agnostic), not colocated with this runner — reach them via an
# explicit sys.path addition since this script runs under WiQAS's own
# interpreter, not Lyra's, so it can't `import lyra.core...`.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "_shared"))
from runner_loop import run_worker_loop  # noqa: E402


def setup():
    from src.retrieval.retriever import WiQASRetriever

    return WiQASRetriever()


def handle(retriever, args: dict) -> dict:
    result = retriever.query(
        query_text=args["query_text"],
        k=args.get("k", 5),
        search_type=args.get("search_type", "hybrid"),
        enable_reranking=args.get("enable_reranking", False),
        enable_mmr=args.get("enable_mmr", True),
        formatted=False,
        include_timing=args.get("include_timing", False),
        enable_cross_lingual=args.get("enable_cross_lingual"),
        enable_query_decomposition=args.get("enable_query_decomposition", False),
    )

    if isinstance(result, dict):
        # include_timing=True path: {"results": [...], "timing": TimingBreakdown}
        results = result["results"]
        timing = result.get("timing")
        timing = timing.__dict__ if hasattr(timing, "__dict__") else timing
    else:
        results = result
        timing = None

    return {
        "results": [r.to_dict() for r in results],
        "timing": timing,
    }


if __name__ == "__main__":
    sys.exit(run_worker_loop(setup, handle))
