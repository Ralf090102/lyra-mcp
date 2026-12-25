"""Runs the current loop in a thread, so that sync functions can wait for async ones."""

from __future__ import annotations

import asyncio
import sys
import threading

loop = asyncio.get_event_loop()
threading.Thread(target=loop.run_forever, daemon=True).start()


async def search(query: str) -> list[str]:
    await asyncio.sleep(0)
    return [query]


def search_from_outside(query: str) -> list[str]:
    return asyncio.run_coroutine_threadsafe(search(query), loop).result()


async def exits(query: str) -> list[str]:
    sys.exit(3)


def returns_a_future(query: str) -> asyncio.Future[list[str]]:
    """Something to await that is no coroutine."""
    return asyncio.wrap_future(asyncio.run_coroutine_threadsafe(search(query), loop), loop=loop)
