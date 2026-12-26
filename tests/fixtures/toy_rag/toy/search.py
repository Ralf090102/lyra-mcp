"""A retriever and a reranker over five sentences, by counting shared words."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

DOCUMENTS = {
    "cat": "Cats purr when they are happy, and a purr can also calm a cat that is hurt. " * 12,
    "dog": "Dogs bark at strangers. A dog learns its name within days.",
    "fish": "Fish sleep with their eyes open.",
    "bayanihan": "Ang bayanihan ay pagtutulungan ng magkakapitbahay. 日本語もある。",
    "owl": "Owls turn their heads, not their eyes.",
}


def count(event: str) -> None:
    """Record an event, so tests can see how often something was built or called."""
    target = os.environ.get("TOY_COUNTER")
    if target:
        with Path(target).open("a", encoding="utf-8") as file:
            file.write(event + "\n")


def words(text: str) -> set[str]:
    return {word.strip(".,?!").lower().rstrip("s") for word in text.split()}


class Hit:
    def __init__(self, document_id: str, content: str, score: float) -> None:
        self.document_id = document_id
        self.content = content
        self.score = score
        self.metadata = {"length": len(content), "source": f"{document_id}.txt"}


class Retriever:
    def __init__(self) -> None:
        count("build retriever")
        print("loading the retriever")  # targets print; Lyra has to cope

    def query(self, query_text: str, k: int = 3, min_score: float = 0.0, formatted: bool = False) -> Any:
        """Hits and a timing, or one text when `formatted`."""
        count("query")
        asked = words(query_text)
        hits = [Hit(key, text, len(asked & words(text)) / max(len(asked), 1)) for key, text in DOCUMENTS.items()]
        hits = sorted((hit for hit in hits if hit.score > min_score), key=lambda hit: -hit.score)[:k]
        if formatted:
            return "\n".join(hit.content for hit in hits)
        return hits, {"total": 0.01}


class Reranker:
    def __init__(self) -> None:
        count("build reranker")

    def rerank(self, query: str, search_results: list[dict[str, Any]], top_k: int = 2) -> list[dict[str, Any]]:
        """Shorter documents first. Takes and returns dicts."""
        count("rerank")
        ranked = sorted(search_results, key=lambda result: len(result["content"]))
        return [{**result, "score": 1.0 / (index + 1)} for index, result in enumerate(ranked[:top_k])]
