"""The worker script as a real process, spoken to over its pipes, as `lyra.runtime.process` does.

`LYRA_COMPAT_PYTHON` names another interpreter to run every worker with; without it they use this one.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from lyra.manifest import Manifest, load_manifest
from lyra.models import StageDescription
from tests.toy import make_home

pytestmark = pytest.mark.worker_compat

WORKER = Path(__file__).resolve().parents[2] / "src" / "lyra" / "worker" / "main.py"
TARGETS = Path(__file__).resolve().parents[1] / "fixtures" / "worker_targets"
# An empty value is a mistake in CI, and fails here instead of testing the wrong interpreter.
PYTHON = os.environ.get("LYRA_COMPAT_PYTHON", sys.executable)
REPLY_S = 20


class Worker:
    """One running worker. Every line it writes to stdout has to be JSON."""

    def __init__(self, root: Path, stderr: Path, env: dict[str, str]) -> None:
        self.stderr = stderr
        with stderr.open("wb") as errors:
            self.process = subprocess.Popen(
                [PYTHON, str(WORKER)],
                cwd=root,
                env={**os.environ, "PYTHONIOENCODING": "utf-8", **env},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=errors,
            )
        self.lines: queue.Queue[bytes] = queue.Queue()
        self.id = 0
        threading.Thread(target=self._read, daemon=True).start()
        self.ready = self.reply()

    def _read(self) -> None:
        assert self.process.stdout
        for line in self.process.stdout:
            self.lines.put(line)
        self.lines.put(b"")  # end of file

    def write(self, line: bytes) -> None:
        assert self.process.stdin
        self.process.stdin.write(line + b"\n")
        self.process.stdin.flush()

    def line(self, within: float = REPLY_S) -> bytes:
        try:
            return self.lines.get(timeout=within)
        except queue.Empty:
            pytest.fail(f"no reply within {within} s. stderr: {self.errors()}")

    def reply(self) -> dict[str, Any]:
        line = self.line()
        if not line:
            pytest.fail(f"the worker ended. stderr: {self.errors()}")
        return json.loads(line)

    def send(self, op: str, call: str, **rest: Any) -> int:
        """Send one request without waiting. `takes` is the manifest's `input`; by default names stay as they are."""
        given = rest.pop("input", {})
        takes = rest.pop("takes", {name: name for name in given})
        stage = {"kind": rest.pop("kind", "retrieve"), "call": call, "input": takes, "hooks": rest.pop("hooks", None)}
        self.id += 1
        request = {"id": self.id, "op": op, "stage": stage}
        if op == "call":
            request |= {"input": given, "args": {}, "mapping": {}, "detect": True}
        self.write(json.dumps(request | rest).encode())
        return self.id

    def ask(self, op: str, call: str, **rest: Any) -> dict[str, Any]:
        sent = self.send(op, call, **rest)
        reply = self.reply()
        assert reply["id"] == sent
        return reply

    def good(self, op: str, call: str, **rest: Any) -> dict[str, Any]:
        reply = self.ask(op, call, **rest)
        assert reply["ok"], reply
        return reply["data"]

    def bad(self, op: str, call: str, **rest: Any) -> dict[str, Any]:
        reply = self.ask(op, call, **rest)
        assert not reply["ok"], reply
        return reply["error"]

    def errors(self) -> str:
        return self.stderr.read_text(encoding="utf-8", errors="replace")

    def close(self) -> int:
        """Close its stdin, as happens when Lyra ends, and return its exit code."""
        assert self.process.stdin
        self.process.stdin.close()
        return self.process.wait(timeout=2)


Start = Callable[..., Worker]


@pytest.fixture
def start(tmp_path: Path) -> Iterator[Start]:
    started: list[Worker] = []

    def start(root: Path = TARGETS, **env: str) -> Worker:
        worker = Worker(root, tmp_path / f"stderr{len(started)}.txt", env)
        started.append(worker)
        return worker

    yield start
    for worker in started:
        worker.process.kill()
        worker.process.wait(timeout=5)
        for pipe in (worker.process.stdin, worker.process.stdout):
            if pipe and pipe is not worker.process.stdout:
                try:
                    pipe.close()
                except OSError:
                    pass


def toy(tmp_path: Path) -> tuple[Manifest, Callable[[str], dict[str, Any]]]:
    """The toy project's manifest, and what one of its stages looks like in a request."""
    manifest = load_manifest(make_home(tmp_path) / "projects" / "toy.toml")

    def request(name: str) -> dict[str, Any]:
        stage = manifest.stages[name]
        return {"call": stage.call, "kind": stage.kind, "takes": stage.input, "hooks": str(manifest.hooks)}

    return manifest, request


def test_it_says_when_it_is_ready_and_which_python_it_is(start: Start) -> None:
    code = "import platform; print(platform.python_version())"
    version = subprocess.run([PYTHON, "-c", code], capture_output=True, text=True, timeout=30).stdout.strip()
    assert start().ready == {"ready": True, "python": version}


def test_describe_lists_what_the_function_takes(start: Start, tmp_path: Path) -> None:
    manifest, stage = toy(tmp_path)
    worker = start(manifest.root, **manifest.env)
    data = worker.good("describe", **stage("retrieve"))
    described = StageDescription.model_validate(data)
    assert [param.model_dump() for param in described.params] == [
        {"name": "query_text", "type": "str", "required": True, "default": None, "bound_to": "query"},
        {"name": "k", "type": "int", "required": False, "default": 3, "bound_to": None},
        {"name": "min_score", "type": "float", "required": False, "default": 0.0, "bound_to": None},
        {"name": "formatted", "type": "bool", "required": False, "default": False, "bound_to": None},
    ]
    assert not described.accepts_extra


def contents(data: dict[str, Any]) -> list[str]:
    return [document["content"] for document in data["documents"]]


def test_the_four_stage_kinds_of_the_toy_rag_in_one_process(start: Start, tmp_path: Path) -> None:
    manifest, stage = toy(tmp_path)
    worker = start(manifest.root, **manifest.env)
    query = "Do cats purr or do dogs bark?"
    found = worker.good("call", input={"query": query}, args={"k": 2}, **stage("retrieve"))
    assert [(document["id"], document["score"]) for document in found["documents"]] == [("cat", 2 / 6), ("dog", 2 / 6)]
    assert found["documents"][1]["metadata"] == {"length": 58, "source": "dog.txt"}
    assert found["mapping"] == {
        "documents": "0",
        "id": "document_id",
        "content": "content",
        "score": "score",
        "metadata": "metadata",
        "answer": None,
        "scores": None,
    }
    assert found["warnings"] == []
    documents = found["documents"]
    ranked = worker.good("call", input={"query": query, "documents": documents}, **stage("rerank"))
    assert [document["id"] for document in ranked["documents"]] == ["dog", "cat"]
    documents = ranked["documents"]
    written = worker.good("call", input={"query": query, "documents": documents}, **stage("generate"))
    assert written["answer"] == "Dogs bark at strangers. A dog learns its name within days."
    given = {"answer": "a dog barks", "reference": "Dogs bark", "documents": documents[:1]}
    judged = worker.good("call", input=given, **stage("evaluate"))
    assert judged["scores"] == {"overlap": 1.0, "context_chars": 58}


def test_what_a_target_prints_goes_to_stderr(start: Start) -> None:
    worker = start()
    assert contents(worker.good("call", "noisy:prints", input={"query": "hi"})) == ["hi"]
    assert worker.close() == 0
    printed = worker.errors()
    for text in ("by print 日本語", "by sys.__stdout__", "by os.write", "by a child"):
        assert text in printed


def test_a_child_that_reads_stdin_neither_hangs_nor_takes_the_next_request(start: Start) -> None:
    worker = start()
    first = worker.send("call", "noisy:child_reads_stdin", input={"query": "one"})
    second = worker.send("call", "noisy:child_reads_stdin", input={"query": "two"})
    replies = [worker.reply(), worker.reply()]
    assert [(reply["id"], contents(reply["data"])) for reply in replies] == [(first, ["one"]), (second, ["two"])]


def test_a_child_that_outlives_the_worker_does_not_hold_its_pipes(start: Start, tmp_path: Path) -> None:
    worker = start()
    stop = tmp_path / "stop"
    worker.good("call", "noisy:leaves_a_child", input={"query": str(stop)})
    try:
        worker.close()
        assert worker.line(within=2) == b""
    finally:
        stop.touch()


def test_closing_stdin_ends_the_worker_during_a_call(start: Start, tmp_path: Path) -> None:
    worker = start()
    begun = tmp_path / "begun"
    worker.send("call", "noisy:sleeps", input={"query": str(begun)})
    wait_for(begun)
    assert worker.close() == 0


def wait_for(file: Path) -> None:
    for _ in range(200):
        if file.exists():
            return
        time.sleep(0.05)
    pytest.fail(f"{file.name} never appeared")
