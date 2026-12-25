"""Chooses a kind of loop, then uses it."""

from aio import kinds

kinds.choose(kinds.Kind)

from aio.plain import Embedder, Retriever  # noqa: E402, F401 - in the order targets do it
