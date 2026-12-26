"""Makes a loop of its own and builds a client for it, without a word about policies."""

import asyncio

from aio import kinds

loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)
client = kinds.Client()
