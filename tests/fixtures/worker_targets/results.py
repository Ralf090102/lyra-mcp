"""Functions whose results are streamed, or not what the stage needs."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from typing import Any


def stream(query: str) -> Iterator[str]:
    yield query


async def async_stream(query: str) -> AsyncIterator[str]:
    yield query


async def awaited_stream(query: str) -> Iterator[str]:
    return stream(query)


def refused(query: str) -> dict[str, Any]:
    return {"status": "the index is offline"}


def renamed(query: str) -> dict[str, Any]:
    return {"items": [{"body_text": query, "text": "a title", "relevance": 0.5, "score": 9}]}


def echo(query: str, times: int = 1) -> list[str]:
    return [query * times]


def told(query: str, context: Any = None) -> dict[str, Any]:
    return {"answer": "yes", "sent": {"context": context}}


def judged(answer: str) -> dict[str, Any]:
    return {"correct": answer == "right", "clear": None, "judge": "a rule"}
