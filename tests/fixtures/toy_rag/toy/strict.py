"""A reranker with a cutoff that can only be set from outside, by an environment variable read at import."""

from __future__ import annotations

import os
from typing import Any

from toy.search import Reranker, words

CUTOFF = float(os.environ.get("TOY_CUTOFF", "0"))
_reranker = Reranker()


def share(query: str, content: str) -> float:
    asked = words(query)
    return len(asked & words(content)) / max(len(asked), 1)


def rerank(query: str, search_results: list[dict[str, Any]], top_k: int = 2) -> list[dict[str, Any]]:
    """Leaves out what shares too few words with the question."""
    ranked = _reranker.rerank(query, search_results, len(search_results))
    return [result for result in ranked if share(query, result["content"]) >= CUTOFF][:top_k]
