"""Builds a client, and then fetches something on a loop of its own that it closes again."""

import asyncio

from aio.kinds import Client

client = Client()
loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)
loop.run_until_complete(asyncio.sleep(0))
loop.close()
