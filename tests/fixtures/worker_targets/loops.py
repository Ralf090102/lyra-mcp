"""What targets do with event loops. A stage of one kind must not get in the way of another."""

from __future__ import annotations

import asyncio
import sys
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


async def exits(query: str) -> list[str]:
    sys.exit(3)


def runs_its_own(query: str) -> list[str]:
    async def answer() -> list[str]:
        return [query]

    return asyncio.run(answer())


def closes_the_loop(query: str) -> list[str]:
    asyncio.get_event_loop().close()
    return [query]


def waits_itself(query: str) -> list[str]:
    """A sync function around the client that was built at import."""
    return asyncio.get_event_loop().run_until_complete(client.search(query))


class ClosesTheLoop:
    """Fetches its settings on the current loop, and closes it as if it were its own."""

    def __init__(self) -> None:
        loop = asyncio.get_event_loop()
        self.answer = loop.run_until_complete(asyncio.sleep(0, "fetched"))
        loop.close()

    async def search(self, query: str) -> list[str]:
        return [self.answer]


def returns_a_future(query: str) -> asyncio.Future[list[str]]:
    """Something to await that is no coroutine."""
    answer = asyncio.get_event_loop().create_future()
    answer.set_result([query])
    return answer
