"""A retriever that can fail in every way, and records each time it is built or asked."""

from __future__ import annotations

import datetime
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any


def count(event: str) -> None:
    with Path(os.environ["COUNTER"]).open("a", encoding="utf-8") as file:
        file.write(event + "\n")


class Unprintable(Exception):
    def __str__(self) -> str:
        raise RuntimeError("no text for you")


def raise_unprintable() -> None:
    raise Unprintable


def raise_error() -> None:
    raise LookupError("the index is empty: 日本語")


def interrupt() -> None:
    threading.Thread(target=time.sleep, args=(30,)).start()
    raise KeyboardInterrupt


WAYS = {"raise": raise_error, "exit": lambda: sys.exit(3), "unprintable": raise_unprintable, "interrupt": interrupt}


class Retriever:
    def __init__(self) -> None:
        count("build")

    def query(self, query: str, way: str = "", metadata: Any = None) -> list[dict[str, Any]]:
        count("query")
        WAYS.get(way, lambda: None)()
        if way == "datetime":
            metadata = {"when": datetime.datetime(2026, 12, 25, 12, 0)}
        if way == "huge number":
            metadata = {"n": 10**5000}
        return [{"id": 1, "content": query, "metadata": metadata or {}}]

    def warm(self, query: str) -> list[str]:
        return [query]


class NeedsConfig:
    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config

    def query(self, query: str) -> list[str]:
        return [query]


class NeedsModel:
    """Fails to build until the model file is there."""

    def __init__(self) -> None:
        count("try")
        if not os.path.exists(os.environ["MODEL_FILE"]):
            raise FileNotFoundError("the model isn't downloaded")

    def query(self, query: str) -> list[str]:
        return [query]
