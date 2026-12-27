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


class ExitsWhenPrinted(Exception):
    def __str__(self) -> str:
        sys.exit(4)


def raise_unprintable() -> None:
    raise Unprintable


def raise_exits_when_printed() -> None:
    raise ExitsWhenPrinted


def raise_error() -> None:
    raise LookupError("the index is empty: 日本語")


def raise_long() -> None:
    try:
        raise LookupError("the start" + "." * 5000 + "the end")
    except LookupError as error:
        raise RuntimeError("no index") from error


def interrupt() -> None:
    threading.Thread(target=time.sleep, args=(30,)).start()
    raise KeyboardInterrupt


WAYS = {
    "raise": raise_error,
    "raise long": raise_long,
    "exit": lambda: sys.exit(3),
    "unprintable": raise_unprintable,
    "exits when printed": raise_exits_when_printed,
    "interrupt": interrupt,
}


class ClosedCursor(list):  # type: ignore[type-arg]
    """Rows that are fetched when they are read, by then too late."""

    def __getitem__(self, index: Any) -> Any:
        raise ConnectionError("the cursor is closed")

    __iter__ = __getitem__  # type: ignore[assignment]


class Retriever:
    def __init__(self) -> None:
        count("build")

    def query(self, query: str, way: str = "", metadata: Any = None) -> list[dict[str, Any]]:
        count("query")
        WAYS.get(way, lambda: None)()
        if way == "datetime":
            metadata = {"when": datetime.datetime(2026, 12, 25, 12, 0)}
        if way == "closed cursor":
            return ClosedCursor([query])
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


class HalfBuilt:
    """`__getattr__` never ends while `_index` is missing, and Python calls it to suggest names in a traceback."""

    def __init__(self) -> None:
        threading.Thread(target=time.sleep, args=(5,)).start()
        self._index = faiss.IndexFlatIP(3)  # type: ignore[name-defined]  # noqa: F821 - a forgotten import

    def __getattr__(self, name: str) -> Any:
        return getattr(self._index, name)
