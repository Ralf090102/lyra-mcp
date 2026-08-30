"""Runner shim: WiQAS eval (RAGAS answer_similarity).

Invoked as:
    <WiQAS venv python> eval_runner.py

with cwd == WiQAS repo root (the caller's responsibility — see
src/lyra/core/subprocess_adapter.py), same convention as every other
WiQAS runner.

Unlike retrieval/reranking, this module isn't reached via
`from src.evaluation... import ...` — src/evaluation/[3] ragas/ has no
__init__.py making it a real package (confirmed by direct investigation),
and its files (ragas_eval.py, ragas_fixed.py) are written as standalone
CLI scripts, not library modules. ragas_fixed.py is the one to use:
ragas_eval.py (the file WiQAS's own docs point to) is confirmed broken —
it references `json`, `argparse`, `evaluate`, and the ragas metric objects
without ever importing them, so it raises NameError at call time despite
importing cleanly at module load. Reached here via an explicit sys.path
addition to its own directory, then a bare top-level import.

This script is stdlib-only (no pydantic, no lyra import) — it's executed by
WiQAS's own interpreter, not Lyra's.

stdin: one JSON object
    {
      "question": str,
      "ground_truth": str,
      "answer": str,
      "contexts": list[str],
      "model_name": str,          # chat model for setup's connectivity test
      "use_all_metrics": bool     # False (default): answer_similarity only
    }

stdout: exactly one JSON object, one of:
    {"ok": true, "data": {"question": ..., "faithfulness": float|null, ..., "overall_score": float, ...}}
    {"ok": false, "error": {"type": "...", "message": "..."}}

Real live dependency, unlike retrieval/reranking: WiQAS's own
setup_ollama_for_ragas() (in ragas_fixed.py) unconditionally makes a real
chat-completion call to Ollama's OpenAI-compatible endpoint to test
connectivity, even when use_all_metrics=False means that chat model is
never actually used for scoring (answer_similarity is embeddings-only).
This can't be skipped without modifying WiQAS's own code, which this
adapter never does. A running Ollama server with `model_name` and
`nomic-embed-text` both pulled is a hard precondition for this stage.

See src/lyra/core/subprocess_adapter.py's module docstring for the full
runner-script contract this must satisfy.
"""

from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path


def main() -> int:
    sys.path.insert(0, str(Path.cwd()))

    try:
        raw = sys.stdin.read().lstrip("﻿")  # tolerate a UTF-8 BOM (e.g. from PowerShell pipes)
        args = json.loads(raw)
    except Exception as e:
        print(json.dumps({"ok": False, "error": {"type": type(e).__name__, "message": f"bad stdin: {e}"}}))
        return 0

    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "_shared"))
        from shim_io import redirect_fd_stdout_to_stderr

        # ragas_fixed.py's own logging already defaults to stderr (bare
        # logging.basicConfig(), no rich.Console() involved — unlike
        # WiQAS's main utils.py). Still wrapped for safety: ragas/datasets/
        # transformers are known to sometimes emit progress bars straight
        # to stdout, and this is already-shared, zero-cost infrastructure.
        with redirect_fd_stdout_to_stderr():
            # The literal folder, not a package — no __init__.py exists
            # under src/evaluation/ turning "[3] ragas" into an importable
            # dotted path, confirmed by direct investigation. Reach it by
            # adding its own directory to sys.path and importing the
            # module bare, the way its own __main__ block is meant to run.
            eval_dir = Path.cwd() / "src" / "evaluation" / "[3] ragas"
            sys.path.insert(0, str(eval_dir))
            from ragas_fixed import EvaluationInput, evaluate_with_ragas, setup_ollama_for_ragas

            model_name = args.get("model_name") or "mistral:latest"
            llm, embeddings = setup_ollama_for_ragas(model_name)

            item = EvaluationInput(
                question=args["question"],
                ground_truth=args["ground_truth"],
                answer=args["answer"],
                contexts=args.get("contexts") or [],
            )
            results = evaluate_with_ragas(
                [item],
                llm,
                embeddings,
                model_name,
                use_all_metrics=args.get("use_all_metrics", False),
            )

        data = dataclasses.asdict(results[0])
        print(json.dumps({"ok": True, "data": data}))
        return 0
    except Exception as e:
        # Any WiQAS-side failure (Ollama unreachable, model not pulled,
        # ragas timeout, bad args, ...) is reported as a structured error
        # envelope rather than left to crash uncaught.
        print(json.dumps({"ok": False, "error": {"type": type(e).__name__, "message": str(e)}}))
        return 0


if __name__ == "__main__":
    sys.exit(main())
