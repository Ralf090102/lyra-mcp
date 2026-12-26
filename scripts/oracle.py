"""Call Orion's or WiQAS's retriever and reranker directly, and compare with what Lyra returned.

Run it with the target's own Python, in the target's folder. It uses nothing of Lyra's. The file is JSON:
{"query": text, "retrieve": {"args": {...}, "documents": [...]}, "rerank": {"args": {...}, "documents": [...]}}

    cd <target> && .venv/Scripts/python <this file> lyra.json

Exit 0: the same documents in the same order, with scores within 1e-6. Exit 1: not. Exit 2: nothing was compared.
"""

import contextlib
import json
import os
import sys
from typing import Any

Document = tuple[str, float, str]

sys.path.insert(0, os.getcwd())


def direct(query: str, retrieve_args: dict[str, Any], rerank_args: dict[str, Any]) -> list[list[Document]]:
    """Both results as (id, score, text), from the target's own classes."""
    from src.retrieval import retriever  # type: ignore[import-not-found]
    from src.retrieval.reranker import RerankerManager  # type: ignore[import-not-found]

    make = getattr(retriever, "OrionRetriever", None) or retriever.WiQASRetriever
    found = make().query(query, **retrieve_args)
    if isinstance(found, tuple):  # Orion returns its timing too
        found = found[0]
    given = [{"id": r.document_id, "content": r.content, "metadata": r.metadata, "score": r.score} for r in found]
    ranked = RerankerManager().rerank_search_results(query, given, **rerank_args)
    return [[(d["id"], float(d["score"]), d["content"]) for d in documents] for documents in (given, ranked)]


def differences(stage: str, ours: list[Document], theirs: list[Document]) -> list[str]:
    if [one[0] for one in ours] != [one[0] for one in theirs]:
        return [f"{stage}: Lyra has {[one[0] for one in ours]}, the target {[one[0] for one in theirs]}"]
    told = []
    for (name, score, text), (_, expected, same) in zip(ours, theirs, strict=True):
        if abs(score - expected) > 1e-6:
            told.append(f"{stage}: {name} has the score {score} in Lyra and {expected} in the target")
        if text != same:
            told.append(f"{stage}: {name} has another text")
    return told


def main() -> int:
    with open(sys.argv[1], encoding="utf-8") as file:
        lyra = json.load(file)
    with contextlib.redirect_stdout(sys.stderr):
        results = direct(lyra["query"], lyra["retrieve"]["args"], lyra["rerank"]["args"])
    told = []
    for stage, theirs in zip(("retrieve", "rerank"), results, strict=True):
        ours = [(d["id"], d["score"], d["content"]) for d in lyra[stage]["documents"]]
        if not theirs:
            print(f"{stage}: the target returned nothing")
            return 2
        told += differences(stage, ours, theirs)
        print(f"{stage}: {len(theirs)} documents, the first one {theirs[0][0]} with {theirs[0][1]:.6f}")
    print("\n".join(told) or "the same")
    return 1 if told else 0


if __name__ == "__main__":
    try:
        code = main()
    except Exception:  # noqa: BLE001 - whatever stops the direct call, nothing was compared
        import traceback

        traceback.print_exc()
        code = 2
    sys.stdout.flush()
    os._exit(code)  # past the target's threads
