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

stdin: one JSON object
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

stdout: exactly one JSON object, one of:
    {"ok": true, "data": {"results": [<SearchResult.to_dict()>, ...], "timing": {...} | null}}
    {"ok": false, "error": {"type": "...", "message": "..."}}

See src/lyra/core/subprocess_adapter.py's module docstring for the full
runner-script contract this must satisfy (exit 0 in both ok/error cases;
stdout carries nothing but the single JSON envelope; logs go to stderr).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> int:
    # Relies on the caller having set cwd=<WiQAS repo root> — that's what
    # makes `from src.retrieval... import ...` resolve, since WiQAS's
    # internal imports are rooted at its repo root, not at "src" itself.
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

        # WiQAS's own logging (src/utilities/utils.py's rich Console)
        # prints info/success/warning messages straight to stdout — this
        # keeps that off our JSON-only stdout contract. See shim_io.py's
        # module docstring for why this needs an OS-fd-level redirect.
        with redirect_fd_stdout_to_stderr():
            from src.retrieval.retriever import WiQASRetriever

            retriever = WiQASRetriever()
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

        data = {
            "results": [r.to_dict() for r in results],
            "timing": timing,
        }
        print(json.dumps({"ok": True, "data": data}))
        return 0
    except Exception as e:
        # Any WiQAS-side failure (empty Chroma collection, model load
        # failure, bad args, ...) is reported as a structured error
        # envelope rather than left to crash uncaught, so the caller gets
        # a clean typed message instead of having to parse a traceback
        # off stderr.
        print(json.dumps({"ok": False, "error": {"type": type(e).__name__, "message": str(e)}}))
        return 0


if __name__ == "__main__":
    sys.exit(main())
