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

Persistent-worker shape, deliberately conservative: setup() only imports
ragas_fixed once per worker lifetime — it does NOT call
setup_ollama_for_ragas() there. That call stays in handle(), run on every
request, because model_name is a per-request field and WiQAS's own
setup_ollama_for_ragas() makes a real, unconditional live Ollama
chat-completion round-trip as a connectivity test (even in
answer_similarity-only mode, where that chat model is never used for
scoring). Preserving that per-call behavior exactly is the conservative
choice for v1 — this stage does not attempt to cache or skip it.

Request payload:
    {
      "question": str,
      "ground_truth": str,
      "answer": str,
      "contexts": list[str],
      "model_name": str,          # chat model for setup's connectivity test
      "use_all_metrics": bool     # False (default): answer_similarity only
    }

Response data: {"question": ..., "faithfulness": float|null, ..., "overall_score": float, ...}

Real live dependency, unlike retrieval/reranking: a running Ollama server
with `model_name` and `nomic-embed-text` both pulled is a hard
precondition for every call to this stage, not just the first.

See src/lyra/core/worker_pool.py's module docstring for the full
persistent-worker wire protocol and process-lifecycle contract this must
satisfy.
"""

from __future__ import annotations

import dataclasses
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "_shared"))
from runner_loop import run_worker_loop  # noqa: E402


def setup():
    # The literal folder, not a package — no __init__.py exists under
    # src/evaluation/ turning "[3] ragas" into an importable dotted path,
    # confirmed by direct investigation. Reach it by adding its own
    # directory to sys.path and importing the module bare, the way its own
    # __main__ block is meant to run.
    eval_dir = Path.cwd() / "src" / "evaluation" / "[3] ragas"
    sys.path.insert(0, str(eval_dir))
    from ragas_fixed import EvaluationInput, evaluate_with_ragas, setup_ollama_for_ragas

    return {
        "EvaluationInput": EvaluationInput,
        "evaluate_with_ragas": evaluate_with_ragas,
        "setup_ollama_for_ragas": setup_ollama_for_ragas,
    }


def handle(ctx, args: dict) -> dict:
    model_name = args.get("model_name") or "mistral:latest"
    llm, embeddings = ctx["setup_ollama_for_ragas"](model_name)

    item = ctx["EvaluationInput"](
        question=args["question"],
        ground_truth=args["ground_truth"],
        answer=args["answer"],
        contexts=args.get("contexts") or [],
    )
    results = ctx["evaluate_with_ragas"](
        [item],
        llm,
        embeddings,
        model_name,
        use_all_metrics=args.get("use_all_metrics", False),
    )
    return dataclasses.asdict(results[0])


if __name__ == "__main__":
    sys.exit(run_worker_loop(setup, handle))
