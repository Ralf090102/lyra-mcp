"""Everything a target can do to the process's standard input and output."""

from __future__ import annotations

import multiprocessing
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
    # On Windows this one is told the handles as they are, and has them only if they can be inherited.
    os.spawnv(os.P_WAIT, sys.executable, [sys.executable, "-c", "__import__('sys').stderr.write('by_a_spawned_one')"])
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


def leaves_a_fork(query: str) -> list[str]:
    """A child that shares all of the worker's descriptors, as multiprocessing makes them on Linux."""
    if os.fork() == 0:
        for _ in range(200):
            os.path.exists(query) or time.sleep(0.1)
        os._exit(0)
    return ["left"]


def forks(query: str) -> list[str]:
    """Starts a child that doesn't end by `os._exit`, and says how it ended."""
    child = os.fork()
    if child:
        return [str(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]))]
    if query == "exits":
        sys.exit(3)
    if query == "fails":
        raise LookupError("in the child")
    return ["from the child"]


def shout(text: str) -> str:
    return text.upper()


def uses_a_spawned_process(query: str) -> list[str]:
    """The new process runs the worker script again, under another `__name__`."""
    with multiprocessing.get_context("spawn").Pool(1) as pool:
        return pool.map(shout, [query])


def closes_sys_stderr(query: str) -> list[str]:
    sys.stderr.close()
    return [query]


def closes_descriptor_2(query: str) -> list[str]:
    os.close(2)
    return [query]
