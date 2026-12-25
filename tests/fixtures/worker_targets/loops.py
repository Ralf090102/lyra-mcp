"""What targets do with event loops. A stage of one kind must not get in the way of another."""

from __future__ import annotations

import asyncio
from typing import Any

seen: list[Any] = []


class Client:
    """Belongs to the loop that is current when it is built, as many async database clients do."""

    def __init__(self) -> None:
        self.loop = asyncio.get_event_loop()

    async def search(self, query: str) -> list[str]:
        await asyncio.sleep(0)
        return ["on its own loop" if asyncio.get_running_loop() is self.loop else "on another loop"]


client = Client()


async def count(query: str) -> list[str]:
    """Says how many event loops have served it."""
    loop = asyncio.get_running_loop()
    if loop not in seen:
        seen.append(loop)
    return [str(len(seen))]


async def in_a_thread(query: str) -> list[str]:
    """Needs the loop to be woken from outside."""
    return await asyncio.get_running_loop().run_in_executor(None, lambda: [query])


def runs_its_own(query: str) -> list[str]:
    async def answer() -> list[str]:
        return [query]

    return asyncio.run(answer())


def closes_the_loop(query: str) -> list[str]:
    asyncio.get_event_loop().close()
    return [query]
