"""Makes this Python look like 3.16, which has no loop policies."""

from __future__ import annotations

import asyncio

for name in ("get_event_loop_policy", "set_event_loop_policy"):
    delattr(asyncio, name)


async def search(query: str) -> list[str]:
    return [query]
