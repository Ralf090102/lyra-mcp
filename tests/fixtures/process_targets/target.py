"""Functions that behave and misbehave, for the tests of lyra.runtime.process."""

import os
import subprocess
import sys
import time
from pathlib import Path


def found(content, **metadata):
    return [{"id": str(os.getpid()), "content": content, "metadata": metadata}]


def note(path, text):
    with Path(path).open("a", encoding="utf-8") as file:
        file.write(f"{text}\n")


def echo(query, times=1):
    return found(query * times)


def other(query):
    return found(query)


def slow(query, seconds=0.5, started=None):
    if started:
        note(started, os.getpid())
    time.sleep(seconds)
    return found(query)


def fail(query):
    raise RuntimeError(f"can't do {query}")


def shapeless(query):
    return 5


def crash(query, attempts=None):
    if attempts:
        note(attempts, os.getpid())
    print("Fatal: out of VRAM", file=sys.stderr)
    os._exit(7)


def with_child(query, pids, seconds=0):
    """Start a process that would outlive this one, then take a while."""
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    note(pids, os.getpid())
    note(pids, child.pid)
    time.sleep(seconds)
    return found(query)


def chatty(query):
    for _ in range(1024):
        print("é" * 512, file=sys.stderr)
    return found(query)


def environment(query):
    return found(query, cwd=os.getcwd(), **os.environ)


def long_crash(query):
    print("start " + "x" * 3000 + " end", file=sys.stderr)
    os._exit(7)
