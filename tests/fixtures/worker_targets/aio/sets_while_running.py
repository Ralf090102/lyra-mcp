"""Sync functions that choose a kind of loop when they are called, as wrappers around `asyncio.run` do."""

import asyncio
import warnings

from aio import kinds


def search(query: str) -> list[str]:
    kinds.choose(kinds.Kind)
    return [query]


def undo(query: str) -> list[str]:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        kinds.choose(asyncio.DefaultEventLoopPolicy)
    return [query]
