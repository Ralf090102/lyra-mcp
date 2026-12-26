"""Chooses a kind of loop, and leaves making one to others."""

from aio import kinds

kinds.choose(kinds.Kind)

from aio.kinds import Client, generate  # noqa: E402, F401 - in the order targets do it
from aio.plain import Embedder, Retriever  # noqa: E402, F401
