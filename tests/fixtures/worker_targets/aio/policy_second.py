"""Chooses the same kind of loop as policy_first, and builds a client right after."""

from __future__ import annotations

import asyncio

from aio import kinds

kinds.choose(kinds.Kind)
client = kinds.Client()


async def generate(query: str) -> list[str]:
    return ["a loop of the policy" if asyncio.get_running_loop() in kinds.made else "some other loop"]
