"""Functions whose results are awaited, streamed, or not what the stage needs."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from typing import Any

loops: list[Any] = []


async def awaited(query: str) -> list[str]:
    """Says how many event loops have served it."""
    await asyncio.sleep(0)
    loop = asyncio.get_running_loop()
    if loop not in loops:
        loops.append(loop)
    return [f"{query} on {len(loops)} loop"]


class Client:
    """Needs the loop it is built for to be the one it is called on, as async database clients do."""

    def __init__(self) -> None:
        self.loop = asyncio.get_event_loop()

    async def search(self, query: str) -> list[str]:
        return [f"{query}: {asyncio.get_running_loop() is self.loop}"]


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
