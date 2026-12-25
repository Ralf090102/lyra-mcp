"""Loads its client, and then fails until the model file is there."""

import os

from aio.own_loop import client  # noqa: F401

if not os.path.exists(os.environ["MODEL_FILE"]):
    raise FileNotFoundError("the model isn't downloaded")
