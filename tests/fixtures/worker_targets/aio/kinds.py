"""A kind of event loop to choose, as psycopg needs one on Windows and uvloop brings one on Linux."""

from __future__ import annotations

import asyncio
import warnings

made = []


class Client:
    """Belongs to the loop that is current when it is built. Since 3.14 there may be none, and any will do."""

    def __init__(self) -> None:
        try:
            self.loop = asyncio.get_event_loop()
        except RuntimeError:
            self.loop = None

    async def search(self, query: str) -> list[str]:
        await asyncio.sleep(0)
        return ["on its own loop" if self.loop in (None, asyncio.get_running_loop()) else "on another loop"]


async def generate(query: str) -> list[str]:
    return ["a loop of the policy" if asyncio.get_running_loop() in made else "some other loop"]


def choose(kind: type | None = None) -> None:
    """Set a new policy, of the kind that is set already unless told otherwise."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # policies are on their way out
        asyncio.set_event_loop_policy((kind or type(asyncio.get_event_loop_policy()))())


with warnings.catch_warnings():
    warnings.simplefilter("ignore")

    class Kind(asyncio.DefaultEventLoopPolicy):  # type: ignore[name-defined,misc]
        def new_event_loop(self) -> asyncio.AbstractEventLoop:
            made.append(super().new_event_loop())
            return made[-1]
