"""Builds a client and only then sets a policy, of the kind there was."""

from aio import kinds

client = kinds.Client()
kinds.choose()
