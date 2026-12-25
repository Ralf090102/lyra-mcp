"""Can only be imported once the file named in MODEL_FILE is there."""

import os

if not os.path.exists(os.environ["MODEL_FILE"]):
    raise ImportError("no module named torch_xyz")


def search(query: str) -> "list[str]":
    return [query]
