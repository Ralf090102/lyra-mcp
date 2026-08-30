"""Runner shim: WiQAS reranking.

Invoked as:
    <WiQAS venv python> reranking_runner.py

with cwd == WiQAS repo root (the caller's responsibility — see
src/lyra/core/subprocess_adapter.py — not this script's), for consistency
with retrieval_runner.py even though reranking itself doesn't depend on
any relative-path config (no live DB, just cached cross-encoder weights).

This script is stdlib-only (no pydantic, no lyra import) — it's executed by
WiQAS's own interpreter, not Lyra's.

stdin: one JSON object
    {
      "query": str,
      "search_results": [<dict in SearchResult.to_dict() shape>, ...],
      "top_k": int | null
    }

stdout: exactly one JSON object, one of:
    {"ok": true, "data": {"results": [<dict in SearchResult.to_dict() shape>, ...]}}
    {"ok": false, "error": {"type": "...", "message": "..."}}

First call is expected to be slow: the cross-encoder model
(BAAI/bge-reranker-v2-m3) loads lazily on first use and may need to
download/cache weights. See src/lyra/core/subprocess_adapter.py's module
docstring for the full runner-script contract this must satisfy.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> int:
    # Relies on the caller having set cwd=<WiQAS repo root> — see
    # retrieval_runner.py's docstring for why this matters there; kept
    # here too for consistency across all WiQAS runner scripts.
    sys.path.insert(0, str(Path.cwd()))

    try:
        raw = sys.stdin.read().lstrip("﻿")  # tolerate a UTF-8 BOM (e.g. from PowerShell pipes)
        args = json.loads(raw)
    except Exception as e:
        print(json.dumps({"ok": False, "error": {"type": type(e).__name__, "message": f"bad stdin: {e}"}}))
        return 0

    try:
        # _shim_io.py is shared across all adapters (project-agnostic), not
        # colocated with this runner — reach it via an explicit sys.path
        # addition since this script runs under WiQAS's own interpreter,
        # not Lyra's, so it can't `import lyra.core...`.
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "_shared"))
        from shim_io import redirect_fd_stdout_to_stderr

        # See shim_io.py's module docstring: WiQAS's own logging prints to
        # stdout, which must not pollute our JSON-only stdout contract.
        with redirect_fd_stdout_to_stderr():
            from src.retrieval.reranker import RerankerManager

            reranker = RerankerManager()
            reranked = reranker.rerank_search_results(
                query=args["query"],
                search_results=args["search_results"],
                top_k=args.get("top_k"),
            )

        data = {"results": reranked}
        print(json.dumps({"ok": True, "data": data}))
        return 0
    except Exception as e:
        # Any WiQAS-side failure (model load failure, bad args, ...) is
        # reported as a structured error envelope rather than left to
        # crash uncaught.
        print(json.dumps({"ok": False, "error": {"type": type(e).__name__, "message": str(e)}}))
        return 0


if __name__ == "__main__":
    sys.exit(main())
