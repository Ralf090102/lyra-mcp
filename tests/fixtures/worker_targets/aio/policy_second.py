"""Chooses the same kind of loop as policy_first, and builds a client right after."""

from aio import kinds
from aio.kinds import generate  # noqa: F401

kinds.choose(kinds.Kind)
client = kinds.Client()
