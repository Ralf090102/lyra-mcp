"""Tells which process answered, with which environment, and which earlier ones of the toy were still there."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any

from toy.search import count

VERSION = 1  # a test edits this line


def alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x00100000, False, pid)
        if not handle:
            return False
        waiting = ctypes.windll.kernel32.WaitForSingleObject(handle, 0) != 0
        ctypes.windll.kernel32.CloseHandle(handle)
        return bool(waiting)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def earlier() -> list[int]:
    """The processes that have imported this module, as far as the events tell."""
    file = Path(os.environ["TOY_COUNTER"])
    lines = file.read_text(encoding="utf-8").splitlines() if file.exists() else []
    return [int(line.split()[1]) for line in lines if line.startswith("process ")]


count(f"process {os.getpid()} beside {[pid for pid in earlier() if alive(pid)]}")


def find(query: str, wait_for: str | None = None, die: bool = False) -> list[dict[str, Any]]:
    """One document, about this process. With `wait_for`, only once there is such a file."""
    count(f"find {os.getpid()}")
    while wait_for and not Path(wait_for).exists():
        time.sleep(0.02)
    if die:
        os._exit(7)
    about = {"pid": os.getpid(), "version": VERSION}
    return [{"id": "process", "content": os.environ.get("TOY_MODE", "none"), "metadata": about}]
