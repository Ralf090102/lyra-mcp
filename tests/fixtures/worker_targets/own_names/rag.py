"""A target whose files have the same names as Lyra's."""

import main
import resolve
import shape


def search(query: str) -> "list[str]":
    return [main.NAME, resolve.NAME, shape.NAME]
