"""Runner shim: Orion retrieval.

Invoked as:
    <Orion venv python> retrieval_runner.py

with cwd == Orion repo root (the caller's responsibility — see
src/lyra/core/subprocess_adapter.py — not this script's) so OrionConfig's
relative default paths (e.g. its Chroma persist directory) resolve the
same way they do when Orion runs itself.

This script is stdlib-only (no pydantic, no lyra import) — it's executed by
Orion's own interpreter, not Lyra's, so it must not depend on anything
outside the Python standard library plus whatever Orion itself provides.

Persistent-worker shape: setup() constructs OrionRetriever() once per
worker lifetime, matching WiQAS's own retrieval_runner.py convention —
whatever lazy initialization OrionRetriever() itself does on first query
is paid once by the worker's first request, and every later request
against the same worker reuses it.

Request payload:
    {
      "query_text": str,
      "k": int,
      "search_type": str,          # "semantic" | "hybrid"
      "enable_reranking": bool,
      "enable_mmr": bool,
      "return_timing": bool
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

# Relies on the caller having set cwd=<Orion repo root> — that's what
# makes `from src.retrieval... import ...` resolve, since Orion's internal
# imports are rooted at its repo root, not at "src" itself.
sys.path.insert(0, str(Path.cwd()))

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "_shared"))
from runner_loop import run_worker_loop  # noqa: E402


def setup():
    from src.retrieval.retriever import OrionRetriever

    return OrionRetriever()


def handle(retriever, args: dict) -> dict:
    result = retriever.query(
        query_text=args["query_text"],
        k=args.get("k", 5),
        search_type=args.get("search_type", "hybrid"),
        enable_reranking=args.get("enable_reranking", False),
        enable_mmr=args.get("enable_mmr", True),
        formatted=False,
        return_timing=args.get("return_timing", False),
    )

    if isinstance(result, tuple):
        # return_timing=True path: (results_or_str, TimingBreakdown)
        results, timing = result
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
