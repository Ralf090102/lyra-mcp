"""Chooses its kind of event loop at import, as psycopg needs on Windows and uvloop on Linux."""

from __future__ import annotations

import asyncio
import warnings

made = []


class Client:
    def __init__(self) -> None:
        try:
            self.loop = asyncio.get_event_loop()
        except RuntimeError:  # since 3.14 no loop is made for whoever asks
            self.loop = None


with warnings.catch_warnings():
    warnings.simplefilter("ignore")  # policies are on their way out

    class Policy(asyncio.DefaultEventLoopPolicy):  # type: ignore[name-defined,misc]
        def new_event_loop(self) -> asyncio.AbstractEventLoop:
            made.append(super().new_event_loop())
            return made[-1]

    asyncio.set_event_loop_policy(Policy())
    client = Client()


async def search(query: str) -> list[str]:
    loop = asyncio.get_running_loop()
    return [
        "a loop of the policy" if loop in made else "some other loop",
        "the client's loop" if client.loop in (None, loop) else "not the client's loop",
    ]
