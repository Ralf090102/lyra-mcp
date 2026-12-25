"""Everything a target can do to the process's standard input and output."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path


def child(code: str, *arguments: str, **options: object) -> subprocess.Popen[bytes]:
    return subprocess.Popen([sys.executable, "-c", code, *arguments], **options)  # type: ignore[call-overload]


def prints(query: str) -> list[str]:
    print("by print", "日本語")
    sys.__stdout__.write("by sys.__stdout__\n")
    os.write(1, b"by os.write\n")
    child("print('by a child')").wait(10)
    return [query]


def child_reads_stdin(query: str) -> list[str]:
    child("import sys; sys.stdin.read()").wait(30)
    return [query]


# Lives until the file appears, 20 s at most.
WAITS = "import os, sys, time\nfor _ in range(200): os.path.exists(sys.argv[1]) or time.sleep(0.1)"


def leaves_a_child(query: str) -> list[str]:
    """The child gets every handle that can be inherited, and outlives the worker."""
    child(WAITS, query, close_fds=False)
    return ["left"]


def sleeps(query: str) -> list[str]:
    Path(query).touch()
    time.sleep(30)
    return ["woke up"]
