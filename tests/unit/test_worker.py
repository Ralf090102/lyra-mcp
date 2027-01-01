"""The worker script as a real process, spoken to over its pipes, as `lyra.runtime.process` does.

`LYRA_COMPAT_PYTHON` names another interpreter to run every worker with; without it they use this one.
"""

from __future__ import annotations

import ast
import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from lyra.errors import StageFailed
from lyra.manifest import Manifest, load_manifest
from lyra.models import Document, Mapping, Param, StageDescription
from tests.toy import make_home

pytestmark = pytest.mark.worker_compat

WORKER = Path(__file__).resolve().parents[2] / "src" / "lyra" / "worker" / "main.py"
TARGETS = Path(__file__).resolve().parents[1] / "fixtures" / "worker_targets"
# An empty value is a mistake in CI, and fails here instead of testing the wrong interpreter.
PYTHON = os.environ.get("LYRA_COMPAT_PYTHON", sys.executable)
REPLY_S = 20
EMPTY = dict.fromkeys(Mapping.model_fields)


class Worker:
    """One running worker. Every line it writes to stdout has to be JSON."""

    def __init__(
        self, root: Path, stderr: Path, env: dict[str, str], python: str = PYTHON, patience: float = REPLY_S
    ) -> None:
        self.stderr, self.patience = stderr, patience
        with stderr.open("wb") as errors:
            self.process = subprocess.Popen(
                [python, str(WORKER)],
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

    def line(self, within: float | None = None) -> bytes:
        within = within or self.patience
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

    def start(root: Path = TARGETS, python: str = PYTHON, **env: str) -> Worker:
        worker = Worker(root, tmp_path / f"stderr{len(started)}.txt", env, python)
        started.append(worker)
        return worker

    yield start
    for worker in started:
        worker.process.kill()
        worker.process.wait(timeout=5)
        assert worker.process.stdin
        worker.process.stdin.close()


def toy(tmp_path: Path) -> tuple[Manifest, Callable[[str], dict[str, Any]]]:
    """The toy project's manifest, and what one of its stages looks like in a request."""
    manifest = load_manifest(make_home(tmp_path) / "projects" / "toy.toml")

    def request(name: str) -> dict[str, Any]:
        stage = manifest.stages[name]
        return {"call": stage.call, "kind": stage.kind, "takes": stage.input, "hooks": str(manifest.hooks)}

    return manifest, request


def test_it_says_when_it_is_ready_and_which_python_it_is(start: Start, tmp_path: Path) -> None:
    code = "import platform; print(platform.python_version())"
    version = subprocess.run([PYTHON, "-c", code], capture_output=True, text=True, timeout=30).stdout.strip()
    (tmp_path / "hooks.py").write_text("import os\ndef pid(query): return [str(os.getpid())]", encoding="utf-8")
    worker = start()
    [pid] = contents(worker.good("call", "hooks:pid", hooks=str(tmp_path / "hooks.py"), input={"query": "hi"}))
    assert worker.ready == {"ready": True, "python": version, "pid": int(pid)}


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


def answers(worker: Worker, *calls: str) -> list[str]:
    """What each call returns for the query `hi`. A hang fails quickly."""
    worker.patience = 5
    return [contents(worker.good("call", call, input={"query": "hi"}))[0] for call in calls]


def test_the_four_stage_kinds_of_the_toy_rag_in_one_process(start: Start, tmp_path: Path) -> None:
    manifest, stage = toy(tmp_path)
    worker = start(manifest.root, **manifest.env)
    query = "Do cats purr or do dogs bark?"
    found = worker.good("call", input={"query": query}, args={"k": 2}, **stage("retrieve"))
    assert [(document["id"], document["score"]) for document in found["documents"]] == [("cat", 2 / 6), ("dog", 2 / 6)]
    assert found["documents"][1]["metadata"] == {"length": 58, "source": "dog.txt"}
    paths = {"documents": "0", "id": "document_id", "content": "content", "score": "score", "metadata": "metadata"}
    assert found["mapping"] == EMPTY | paths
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
    for text in ("by print 日本語", "by sys.__stdout__", "by os.write", "by a child", "by_a_spawned_one"):
        assert text in printed


def test_a_child_that_reads_stdin_neither_hangs_nor_takes_the_next_request(start: Start) -> None:
    worker = start()
    first = worker.send("call", "noisy:child_reads_stdin", input={"query": "one"})
    second = worker.send("call", "noisy:child_reads_stdin", input={"query": "two"})
    replies = [worker.reply(), worker.reply()]
    assert [(reply["id"], contents(reply["data"])) for reply in replies] == [(first, ["one"]), (second, ["two"])]


FORKS = pytest.mark.skipif(not hasattr(os, "fork"), reason="this system has no fork")


@pytest.mark.parametrize("name", ["leaves_a_child", pytest.param("leaves_a_fork", marks=FORKS)])
def test_a_child_that_outlives_the_worker_does_not_hold_its_pipes(start: Start, tmp_path: Path, name: str) -> None:
    """In a venv that Python itself made, as most targets have: on Windows its `python.exe` hands every pipe on
    twice. Those that uv makes don't. The pipes have the numbers that they got here, after 1100 others."""
    folder = tmp_path / "venv"
    subprocess.run([PYTHON, "-m", "venv", "--without-pip", str(folder)], check=True, timeout=50)
    others = [socket.socket() for _ in range(1100 if os.name == "nt" else 0)]
    worker = start(python=str(folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")))
    for other in others:
        other.close()
    stop = tmp_path / "stop"
    worker.good("call", f"noisy:{name}", input={"query": str(stop)})
    try:
        worker.close()
        assert worker.line(within=2) == b""
    finally:
        stop.touch()


@FORKS
@pytest.mark.parametrize(("way", "status"), [("exits", "3"), ("fails", "1"), ("returns", "0")])
def test_a_forked_child_ends_as_it_would_without_a_worker(start: Start, way: str, status: str) -> None:
    """It neither answers in the worker's place nor waits for requests, and its parent sees its real exit code."""
    worker = start()
    assert contents(worker.good("call", "noisy:forks", input={"query": way})) == [status]
    assert ("LookupError: in the child" in worker.errors()) == (way == "fails")
    assert contents(worker.good("call", "loops:in_a_thread", input={"query": "hi"})) == ["hi"]


def test_a_target_can_use_multiprocessing(start: Start) -> None:
    assert contents(start().good("call", "noisy:uses_a_spawned_process", input={"query": "hi"})) == ["HI"]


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


def test_one_process_survives_every_kind_of_failure(start: Start, tmp_path: Path) -> None:
    """D2 and D4: the cause reaches the caller, and the loaded models stay."""
    counter = tmp_path / "counter"
    worker = start(COUNTER=str(counter), MODEL_FILE=str(tmp_path / "missing"))
    good = {"input": {"query": "hi"}}

    error = worker.bad("call", "failing_import:search", **good)
    assert (error["phase"], error["type"], error["message"]) == ("import", "ImportError", "no module named torch_xyz")
    assert "failing_import.py" in error["traceback"]

    error = worker.bad("call", "rag:NeedsConfig().query", **good)
    assert (error["phase"], error["type"]) == ("construct", "TypeError")
    assert "config" in error["message"]

    error = worker.bad("call", "rag:Retriever().query", **good, args={"enable_timing": True})
    assert (error["phase"], error["type"]) == ("bind", "TypeError")

    error = worker.bad("call", "rag:Retriever().query", **good, args={"way": "raise"})
    assert (error["phase"], error["type"]) == ("call", "LookupError")
    assert error["message"] == "the index is empty: 日本語"

    data = worker.good("call", "rag:Retriever().query", **good, args={"way": "datetime"})
    assert data["documents"][0]["metadata"] == {"when": "2026-12-25T12:00:00"}

    error = worker.bad("call", "rag:Retriever().query", **good, args={"way": "exit"})
    assert (error["phase"], error["type"], error["message"]) == ("call", "SystemExit", "3")

    assert contents(worker.good("call", "rag:Retriever().query", **good)) == ["hi"]
    assert counter.read_text().splitlines() == ["build", *["query"] * 4], "built once, and no failed call was retried"


DEEP = """import importlib


def search(query, way):
    return globals()[way](way)


def plain(way):
    raise ValueError(f"unsupported way: {way}")


def caused(way):
    try:
        plain("inner")
    except ValueError as error:
        raise RuntimeError(f"the search failed: {way}") from error


def followed(way):
    try:
        plain("inner")
    except ValueError:
        raise RuntimeError(f"the search failed: {way}")


def late(way):
    importlib.import_module("fails_at_import")


class Index:
    def __init__(self):
        plain("constructor")
"""


def frame(file: Path, line: int, name: str) -> str:
    """One frame as an error shows it."""
    return f'  File "{file}", line {line}, in {name}\n    {file.read_text().splitlines()[line - 1].strip()}\n'


def deep(start: Start, folder: Path) -> tuple[Path, Callable[..., str]]:
    """A target that fails two calls deep, and the whole text a caller gets for a failed call of it."""
    (folder / "deep.py").write_text(DEEP, encoding="utf-8")
    (folder / "fails_at_import.py").write_text("raise ValueError(f'{1 + 1} models are missing')\n", encoding="utf-8")
    (folder / "typo.py").write_text("def search(query):\n    return query)\n", encoding="utf-8")
    worker = start(folder)

    def told(call: str, **rest: Any) -> str:
        error = worker.bad("call", call, input={"query": "hi"}, **rest)
        text = str(StageFailed(error["phase"], error["type"], error["message"], error["traceback"]))
        assert "importlib" not in text.replace("importlib.import_module(", ""), text
        assert "lyra/worker" not in text.replace("\\", "/"), text
        return text

    return folder / "deep.py", told


def test_an_error_shows_the_frames_of_the_target_and_its_message_once(start: Start, tmp_path: Path) -> None:
    file, told = deep(start, tmp_path)
    frames = frame(file, 5, "search") + frame(file, 9, "plain")
    assert told("deep:search", args={"way": "plain"}) == (
        "ValueError during call: unsupported way: plain\n" + frames.rstrip()
    )
    assert told("deep:Index().search") == (
        "ValueError during construct: unsupported way: constructor\n"
        + (frame(file, 32, "__init__") + frame(file, 9, "plain")).rstrip()
    )


def test_an_error_keeps_the_ones_that_led_to_it(start: Start, tmp_path: Path) -> None:
    file, told = deep(start, tmp_path)
    for way, line, link in (
        ("caused", 14, "The above exception was the direct cause of the following exception:"),
        ("followed", 21, "During handling of the above exception, another exception occurred:"),
    ):
        assert told("deep:search", args={"way": way}) == (
            f"RuntimeError during call: the search failed: {way}\n"
            "Traceback (most recent call last):\n"
            + frame(file, line, way)
            + frame(file, 9, "plain")
            + f"ValueError: unsupported way: inner\n\n{link}\n\n"
            + (frame(file, 5, "search") + frame(file, line + 2, way)).rstrip()
        )


def test_an_error_at_import_leads_into_the_module_that_failed(start: Start, tmp_path: Path) -> None:
    file, told = deep(start, tmp_path)
    broken = frame(tmp_path / "fails_at_import.py", 1, "<module>").rstrip()
    assert told("fails_at_import:search") == "ValueError during import: 2 models are missing\n" + broken
    late = frame(file, 5, "search") + frame(file, 27, "late") + broken
    assert told("deep:search", args={"way": "late"}) == "ValueError during call: 2 models are missing\n" + late
    assert told("nowhere:search") == "ModuleNotFoundError during import: No module named 'nowhere'"
    typo = told("typo:search")
    assert f'File "{tmp_path / "typo.py"}", line 2\n    return query)\n' in typo and typo.count("SyntaxError") == 1


def test_an_error_in_a_hook_shows_the_hooks_frames(start: Start, tmp_path: Path) -> None:
    file, told = deep(start, tmp_path)
    hooks = tmp_path / "toy_hooks.py"
    hooks.write_text("import deep\n\n\ndef find(query):\n    return deep.plain(query)\n", encoding="utf-8")
    frames = frame(hooks, 5, "find") + frame(file, 9, "plain")
    assert told("hooks:find", hooks=str(hooks)) == "ValueError during call: unsupported way: hi\n" + frames.rstrip()


def test_an_error_of_lyras_own_has_no_frames_of_its_own(start: Start, tmp_path: Path) -> None:
    _, told = deep(start, tmp_path)
    (tmp_path / "odd.py").write_text("unreadable = max\n", encoding="utf-8")
    assert told("deep:nothing").startswith("AttributeError during resolve: module 'deep' has no attribute 'nothing'")
    assert "\n" not in told("deep:nothing")
    text = told("odd:unreadable")
    assert text.startswith("TypeError during resolve: odd:unreadable doesn't tell its parameters")
    assert "ValueError: no signature found" in text  # the cause


def test_a_name_that_is_nearly_right_is_told_as_python_tells_it(start: Start, tmp_path: Path) -> None:
    deep(start, tmp_path)
    worker = start(tmp_path)
    message = worker.bad("describe", "deep:Indx().search")["message"]
    assert message.startswith("module 'deep' has no attribute 'Indx'")
    if tuple(map(int, worker.ready["python"].split(".")[:2])) >= (3, 12):
        assert "Did you mean" in message and "Index" in message  # the words differ between versions


def test_an_error_that_holds_others_shows_them(start: Start, tmp_path: Path) -> None:
    """What a task group raises says itself only how many there are."""
    code = "def both(query): raise ExceptionGroup('two failed', [ValueError('no index'), OSError('no model')])\n"
    (tmp_path / "groups.py").write_text(code, encoding="utf-8")
    worker = start(tmp_path)
    error = worker.bad("call", "groups:both", input={"query": "hi"})
    if error["type"] != "NameError":  # before Python 3.11 there are none
        assert "ValueError: no index\n" in error["traceback"] and "OSError: no model" in error["traceback"]
        assert error["message"].startswith("two failed") and "two failed (" not in error["traceback"]


DOCUMENTED = '''
import functools
import inspect


def plain(query):
    """Search the index.

        search_type: 'semantic' or 'hybrid'
    """


def silent(query): ...


def blank(query):
    """   """


def number(query): ...


number.__doc__ = 3


def long(query): ...


long.__doc__ = "é" * 5000


class Search:
    """What the class is for."""

    def __call__(self, query):
        """What a call does."""

    def silent(self, query): ...


class Undocumented:
    """What the class is for."""

    def __call__(self, query): ...


class Raises:
    @property
    def __doc__(self):
        raise RuntimeError("no text for you")

    def __call__(self, query): ...


class Unreadable:
    __call__ = Raises()
    __signature__ = inspect.signature(silent)


class Slots:
    __slots__ = ()

    def __call__(self, query):
        """What a call does."""


class Wrapped:
    """What the decorator is for."""

    def __init__(self, function):
        functools.update_wrapper(self, function)

    def __call__(self, query): ...


search, undocumented, unreadable, slots = Search(), Undocumented(), Unreadable(), Slots()
partial = functools.partial(plain)
wrapped = Wrapped(plain)
'''


@pytest.mark.parametrize(
    ("call", "doc"),
    [
        ("documented:plain", "Search the index.\n\nsearch_type: 'semantic' or 'hybrid'"),
        ("documented:search", "What a call does."),
        ("documented:slots", "What a call does."),
        ("documented:wrapped", "Search the index.\n\nsearch_type: 'semantic' or 'hybrid'"),
        pytest.param("documented:long", "é" * 1500 + "…", id="long"),
        ("documented:silent", None),
        ("documented:Search().silent", None),
        ("documented:undocumented", None),
        ("documented:partial", "Search the index.\n\nsearch_type: 'semantic' or 'hybrid'"),
        ("documented:blank", None),
        ("documented:number", None),
        ("documented:unreadable", None),
    ],
)
def test_describe_gives_the_docstring_of_what_is_called(
    start: Start, tmp_path: Path, call: str, doc: str | None
) -> None:
    (tmp_path / "documented.py").write_text(DOCUMENTED, encoding="utf-8")
    data = start(tmp_path).good("describe", call, takes={"query": "query"})
    assert data["doc"] == doc
    assert [param["name"] for param in data["params"]] == ["query"]


def test_a_bind_error_names_what_does_not_fit_and_lists_what_does(start: Start, tmp_path: Path) -> None:
    """D9: both removed parameters at once, and a renamed input."""
    worker = start(COUNTER=str(tmp_path / "counter"))
    args = {"enable_timing": True, "formatted": False}
    error = worker.bad("call", "rag:Retriever().query", input={"query": "hi"}, takes={"query": "text"}, args=args)
    assert error["phase"] == "bind"
    assert error["message"] == (
        "rag:Retriever().query has no parameter 'text', 'enable_timing', 'formatted' and needs 'query'"
    )
    assert [Param.model_validate(param).name for param in error["params"]] == ["query", "way", "metadata"]


@pytest.mark.parametrize(
    ("call", "phase", "words"),
    [
        ("no_such_module:search", "import", "no_such_module"),
        ("rag:Retreiver().query", "resolve", "Retreiver"),
        ("rag:Retriever().ask", "resolve", "ask"),
        ("rag:WAYS", "resolve", "rag:WAYS can't be called: it is a dict"),
        ("rag:WAYS().query", "resolve", "rag:WAYS can't be called: it is a dict"),
        ("odd_signatures:unreadable", "resolve", "hook"),
        ("odd_signatures:positional", "resolve", "hook"),
    ],
)
@pytest.mark.parametrize("op", ["describe", "call"])
def test_a_call_that_leads_nowhere(start: Start, tmp_path: Path, op: str, call: str, phase: str, words: str) -> None:
    error = start(COUNTER=str(tmp_path / "counter")).bad(op, call, input={"query": "hi"})
    assert error["phase"] == phase and words in error["message"], error


def test_describe_gives_types_as_text_and_defaults_as_json(start: Start) -> None:
    data = start().good("describe", "odd_signatures:annotated", takes={"query": "query"})
    assert [(param["name"], param["type"], param["required"], param["default"]) for param in data["params"]] == [
        ("query", "str", True, None),
        ("limit", "Optional[int]", False, None),
        ("since", "datetime.date", False, "2026-01-01"),
        ("untyped", "Any", False, "<object object>"),
        ("fast", "bool", False, True),
    ]
    assert data["accepts_extra"]


def test_describe_copes_with_types_that_have_no_name(start: Start) -> None:
    worker = start()
    types = [
        param["type"]
        for name in ("injected", "lazy")
        for param in worker.good("describe", f"odd_signatures:{name}")["params"]
    ]
    assert types[0] == types[2] == "str" and types[3] == "Index"
    assert "Annotated[str, " in types[1] and " at 0x" not in types[1]


def test_describe_leaves_self_out(start: Start, tmp_path: Path) -> None:
    data = start(COUNTER=str(tmp_path / "counter")).good("describe", "rag:Retriever.warm")
    assert [param["name"] for param in data["params"]] == ["query"]


def test_extra_arguments_reach_a_function_that_accepts_them(start: Start) -> None:
    data = start().good("call", "odd_signatures:annotated", input={"query": "hi"}, args={"verbose": 1})
    assert contents(data) == ["hi", "verbose"]


def test_functions_of_one_object_share_it(start: Start, tmp_path: Path) -> None:
    counter = tmp_path / "counter"
    worker = start(COUNTER=str(counter))
    worker.good("describe", "rag:Retriever().warm")
    worker.good("call", "rag:Retriever().warm", input={"query": "hi"})
    worker.good("call", "rag:Retriever().query", input={"query": "hi"})
    assert counter.read_text().splitlines() == ["build", "query"]


def test_what_failed_to_load_is_tried_again(start: Start, tmp_path: Path) -> None:
    counter, model = tmp_path / "counter", tmp_path / "model"
    hooks = tmp_path / "hooks.py"
    hooks.write_text("from failing_import import search", encoding="utf-8")
    calls = {"failing_import:search": "import", "hooks:search": "import", "rag:NeedsModel().query": "construct"}
    worker = start(COUNTER=str(counter), MODEL_FILE=str(model))
    for call, phase in calls.items():
        assert worker.bad("call", call, hooks=str(hooks), input={"query": "hi"})["phase"] == phase
    model.touch()
    for call in calls:
        assert contents(worker.good("call", call, hooks=str(hooks), input={"query": "hi"})) == ["hi"]
    assert counter.read_text().splitlines() == ["try", "try"]


def test_an_edited_hooks_file_is_not_taken_from_pythons_cache(start: Start, tmp_path: Path) -> None:
    """Python takes a file of the same size and second for the one it has compiled before."""
    hooks, second = tmp_path / "hooks.py", 1_700_000_000
    for answer in ("old", "new"):
        hooks.write_text(f"def search(query):\n    return ['{answer}']\n", encoding="utf-8")
        os.utime(hooks, (second, second))
        assert contents(start().good("call", "hooks:search", hooks=str(hooks), input={"query": "hi"})) == [answer]
    assert not (tmp_path / "__pycache__").exists()


def test_a_coroutine_is_awaited_on_the_same_loop_each_time(start: Start) -> None:
    worker = start()
    for _ in range(2):
        assert contents(worker.good("call", "loops:count", input={"query": "hi"})) == ["1"]
        assert worker.bad("call", "loops:exits", input={"query": "hi"})["type"] == "SystemExit"


@pytest.mark.parametrize("client", ["client", "Client()"])
def test_an_async_client_is_awaited_on_the_loop_it_was_built_for(start: Start, client: str) -> None:
    """One is built while its module is imported, the other by `()`."""
    data = start().good("call", f"loops:{client}.search", input={"query": "hi"})
    assert contents(data) == ["on its own loop"]


@pytest.mark.parametrize("stage", ["runs_its_own", "closes_the_loop"])
def test_what_one_stage_does_to_the_loop_does_not_reach_another(start: Start, stage: str) -> None:
    worker = start()
    assert contents(worker.good("call", f"loops:{stage}", input={"query": "hi"})) == ["hi"]
    assert contents(worker.good("call", "loops:Client().search", input={"query": "hi"})) == ["on its own loop"]


def test_a_module_may_choose_a_kind_of_loop_and_leave_making_it_to_us(start: Start) -> None:
    """The client is built in the module's first request, by `()`."""
    calls = "aio.policy_first:Client().search", "aio.policy_first:generate"
    assert answers(start(), *calls) == ["on its own loop", "a loop of the policy"]


def test_a_module_that_chooses_a_kind_of_loop_gets_it_and_earlier_ones_keep_theirs(start: Start) -> None:
    worker = start()
    earlier, client = "loops:client.search", "aio.policy_second:client.search"
    assert answers(worker, earlier, client, earlier, client) == ["on its own loop"] * 4
    assert answers(worker, "aio.policy_second:generate") == ["a loop of the policy"]


@pytest.mark.parametrize("first", ["aio.plain", "aio.policy_first"])
@pytest.mark.parametrize("keeps", ["Retriever", "Embedder"])
def test_a_connection_outlives_a_policy_that_another_module_sets(start: Start, first: str, keeps: str) -> None:
    """The second module sets the same kind of policy as the first, or is the only one to set any."""
    query, generate = f"{first}:{keeps}().query", "aio.policy_second:generate"
    found = answers(start(), query, query, generate, query, query)
    assert found == ["hi", "hi", "a loop of the policy", "hi", "hi"]


def test_a_policy_that_a_call_sets_does_not_count_for_the_module_imported_next(start: Start) -> None:
    worker, client = start(), "aio.latecomer:client.search"
    assert answers(worker, "aio.sets_while_running:search", client, client) == ["hi", *["on its own loop"] * 2]
    assert answers(worker, "aio.policy_second:generate") == ["a loop of the policy"]  # it does choose


def test_a_closed_loop_is_replaced_by_one_of_its_kind(start: Start) -> None:
    calls = "aio.sets_while_running:undo", "loops:closes_the_loop", "aio.policy_first:generate"
    assert answers(start(), "aio.policy_first:generate", *calls) == [
        "a loop of the policy",
        "hi",
        "hi",
        "a loop of the policy",
    ]


@pytest.mark.parametrize("client", ["client", "Client()"])
def test_a_loop_that_a_module_closes_again_is_not_its_choice(start: Start, client: str) -> None:
    assert answers(start(), f"aio.closes_own_loop:{client}.search") == ["on its own loop"]


def test_a_module_gets_the_loop_it_makes_and_so_do_modules_after_it(start: Start) -> None:
    calls = "loops:client.search", "aio.own_loop:client.search", "aio.uses_own_loop:client.search"
    assert answers(start(), *calls, *calls) == ["on its own loop"] * 6


def test_a_module_first_loaded_by_another_has_the_loop_of_that_time(start: Start) -> None:
    calls = "aio.uses_own_loop:client.search", "aio.policy_second:client.search", "aio.own_loop:client.search"
    assert answers(start(), *calls, *calls) == ["on its own loop"] * 6


def test_a_hooks_file_gets_the_loop_it_makes(start: Start) -> None:
    worker, hooks = start(), str(TARGETS / "aio" / "own_loop.py")
    assert answers(worker, "loops:client.search") == ["on its own loop"]
    data = worker.good("call", "hooks:client.search", hooks=hooks, input={"query": "hi"})
    assert contents(data) == ["on its own loop"]


def test_a_failed_import_does_not_lose_the_loop_of_what_it_loaded(start: Start, tmp_path: Path) -> None:
    model = tmp_path / "model"
    worker = start(MODEL_FILE=str(model))
    assert worker.bad("call", "aio.fails_once:client.search", input={"query": "hi"})["phase"] == "import"
    model.touch()
    assert answers(worker, "aio.fails_once:client.search", "aio.own_loop:client.search") == ["on its own loop"] * 2


def test_a_client_built_before_a_policy_of_the_same_kind_is_set(start: Start) -> None:
    assert answers(start(), "aio.client_then_policy:client.search") == ["on its own loop"]


def test_a_loop_that_a_target_runs_in_a_thread_serves_coroutines(start: Start) -> None:
    worker = start()
    calls = ("aio.threaded:search_from_outside", "aio.threaded:search", "aio.threaded:returns_a_future")
    assert answers(worker, *calls, "aio.plain:Retriever().query", "loops:in_a_thread") == ["hi"] * 5
    error = worker.bad("call", "aio.threaded:exits", input={"query": "hi"})
    assert (error["phase"], error["type"], error["message"]) == ("call", "SystemExit", "3")
    assert answers(worker, *calls) == ["hi"] * 3


def test_a_constructor_that_closes_the_loop_does_not_fail_the_first_call(start: Start) -> None:
    assert answers(start(), "loops:ClosesTheLoop().search") == ["fetched"]


def test_modules_go_on_sharing_a_loop_after_one_has_closed_it(start: Start) -> None:
    both = "loops:count", "aio.also_counts:count"
    assert answers(start(), *both, "loops:closes_the_loop", *both) == ["1", "1", "hi", "2", "2"]


def test_a_sync_function_can_wait_on_the_current_loop_itself(start: Start) -> None:
    assert answers(start(), "loops:waits_itself", "loops:returns_a_future") == ["on its own loop", "hi"]


def test_it_works_where_python_has_no_loop_policies(start: Start) -> None:
    worker = start()
    for _ in range(2):
        assert contents(worker.good("call", "no_loop_policy:search", input={"query": "hi"})) == ["hi"]


@pytest.mark.parametrize("name", ["stream", "async_stream", "awaited_stream"])
def test_a_stream_is_refused_and_points_to_a_hook(start: Start, name: str) -> None:
    error = start().bad("call", f"results:{name}", kind="generate", input={"query": "hi"})
    assert error["phase"] == "shape" and "hook" in error["message"]
    assert error["shape"] == {"field": "answer", "path": None, "found": []}


def test_a_shape_error_says_what_was_looked_for_and_what_was_there(start: Start) -> None:
    worker = start()
    error = worker.bad("call", "results:refused", input={"query": "hi"})
    assert error["phase"] == "shape" and "the index is offline" in error["message"]
    assert error["shape"] == {"field": "documents", "path": None, "found": ["status"]}
    error = worker.bad("call", "results:refused", input={"query": "hi"}, mapping={"documents": "hits"}, detect=False)
    assert error["shape"] == {"field": "documents", "path": "hits", "found": ["status"]}


def test_a_given_mapping_wins_and_without_detect_nothing_is_added(start: Start) -> None:
    worker = start()
    given = {"documents": "items", "content": "body_text", "score": "relevance"}
    ask = {"input": {"query": "hi"}, "mapping": given}
    detected = worker.good("call", "results:renamed", **ask, detect=True)
    assert contents(detected) == ["hi"] and detected["documents"][0]["score"] == 0.5
    assert detected["mapping"] == EMPTY | given
    fixed = worker.good("call", "results:renamed", **ask | {"mapping": given | {"score": None}}, detect=False)
    assert contents(fixed) == ["hi"] and fixed["documents"][0]["score"] is None
    assert fixed["mapping"] == EMPTY | given | {"score": None}


@pytest.mark.parametrize(
    ("call", "way", "phase", "type_"),
    [
        ("rag:Retriever().query", "unprintable", "call", "Unprintable"),
        ("rag:Retriever().query", "exits when printed", "call", "ExitsWhenPrinted"),
        ("rag:HalfBuilt().query", "", "construct", "NameError"),
        ("rag:Retriever().query", "closed cursor", "shape", "ConnectionError"),
    ],
)
def test_errors_that_are_hard_to_report_are_still_replies(
    start: Start, tmp_path: Path, call: str, way: str, phase: str, type_: str
) -> None:
    worker = start(COUNTER=str(tmp_path / "counter"))
    error = worker.bad("call", call, input={"query": "hi"}, args={"way": way})
    assert (error["phase"], error["type"]) == (phase, type_)
    assert "rag.py" in error["traceback"] and "worker" not in error["traceback"].replace("worker_targets", "")
    assert error.get("shape", {}) == ({"field": None, "path": None, "found": []} if phase == "shape" else {})
    assert contents(worker.good("call", "rag:Retriever().query", input={"query": "hi"})) == ["hi"]


def test_a_long_traceback_keeps_its_end(start: Start, tmp_path: Path) -> None:
    worker = start(COUNTER=str(tmp_path / "counter"))
    error = worker.bad("call", "rag:Retriever().query", input={"query": "hi"}, args={"way": "raise long"})
    assert len(error["traceback"]) == 2000 and "...the end\n" in error["traceback"]
    assert error["traceback"].endswith('raise RuntimeError("no index") from error')
    assert error["message"] == "no index"


@pytest.mark.parametrize("line", [b"{not json", b"[1, 2]", b"", b'"\xff"'])
def test_a_line_that_is_no_request_gets_a_reply_without_an_id(start: Start, line: bytes) -> None:
    worker = start()
    worker.write(line)
    reply = worker.reply()
    assert reply["id"] is None and not reply["ok"] and reply["error"]["message"]
    assert contents(worker.good("call", "results:echo", input={"query": "hi"})) == ["hi"]


def test_a_keyboard_interrupt_ends_the_worker(start: Start, tmp_path: Path) -> None:
    worker = start(COUNTER=str(tmp_path / "counter"))
    worker.send("call", "rag:Retriever().query", input={"query": "hi"}, args={"way": "interrupt"})
    assert worker.line() == b""
    assert worker.process.wait(timeout=5) != 0


def test_a_target_imports_its_own_files_where_names_are_the_same_as_ours(start: Start) -> None:
    worker = start(TARGETS / "own_names")
    data = worker.good("call", "rag:search", input={"query": "hi"})
    assert contents(data) == ["the target's main", "the target's resolve", "the target's shape"]


@pytest.mark.parametrize("env", [{}, {"PYTHONSAFEPATH": "1"}])
def test_the_root_comes_first_and_the_scripts_folder_is_gone(start: Start, env: dict[str, str]) -> None:
    def found(root: Path) -> list[str]:
        return contents(start(root, **env).good("call", "paths:search_path", input={"query": "hi"}))

    path = found(TARGETS)
    assert path[0] == str(TARGETS) and str(WORKER.parent) not in path
    code = "import sys; print(*sys.path[1:], sep='\\n')"
    clean = subprocess.run([PYTHON, "-c", code], capture_output=True, text=True, timeout=30).stdout.splitlines()
    assert path[1:] == clean


def test_a_target_may_change_the_working_directory(start: Start, tmp_path: Path) -> None:
    worker = start()
    moved = contents(worker.good("call", "paths:moves", input={"query": str(tmp_path)}))
    assert Path(moved[0]).samefile(tmp_path)
    assert contents(worker.good("call", "paths:imports_late", input={"query": "hi"})) == ["found"]


def test_text_survives_both_ways(start: Start) -> None:
    worker = start()
    text = "日本語 ñ 🙂 \u2028 \r\n end"
    assert contents(worker.good("call", "results:echo", input={"query": text})) == [text]
    big = worker.good("call", "results:echo", input={"query": "é"}, args={"times": 5_000_000})
    assert contents(big) == ["é" * 5_000_000]


def test_what_a_model_was_given_arrives_as_it_was(start: Start) -> None:
    worker = start()
    ask: dict[str, Any] = {"kind": "generate", "input": {"query": "hi"}, "mapping": {"given": "sent.context"}}

    def given(context: Any, **more: Any) -> Any:
        data = worker.good("call", "results:told", **ask | more, args={"context": context})
        assert data["answer"] == "yes" and data["mapping"]["given"] == "sent.context"
        return data["given"]

    texts = ["[Von: Käse.pdf]\r\nCats purr.\n\n", "日本語 \u2028 end", ""]
    assert given(texts) == texts and given(texts[0]) == texts[:1] and given([]) == []
    fixed = {"answer": "answer", "given": "sent.context"}
    assert given(texts, mapping=fixed, detect=False) == texts
    long = ["é" * 1_000_000, *(f"passage {number}\n" * 100 for number in range(1000))]
    assert given(long) == long
    assert "given" not in worker.good("call", "results:told", **ask | {"mapping": {}}, args={"context": texts})
    error = worker.bad("call", "results:told", **ask, args={"context": ["Cats purr.", 3]})
    assert error["phase"] == "shape" and error["message"].startswith("output.given at 'sent.context' holds an item")
    assert error["shape"] == {"field": "given", "path": "sent.context", "found": ["0", "1"]}


def test_text_that_is_not_unicode_can_still_be_used(start: Start) -> None:
    """Half a surrogate pair, as PDF extractors leave behind, can't be written as JSON for an MCP client."""
    data = start().good("call", "results:echo", input={"query": "a \ud800 b"})
    assert '"a ? b"' in Document.model_validate(data["documents"][0]).model_dump_json()


def test_an_old_python_is_refused_in_one_line() -> None:
    """The version is faked here; the script was run once with a real 3.8."""
    code = "import runpy, sys; sys.version_info = (3, 8, 19); runpy.run_path(sys.argv[1], run_name='__main__')"
    done = subprocess.run([PYTHON, "-c", code, str(WORKER)], capture_output=True, text=True, timeout=30)
    assert (done.returncode, done.stdout) == (3, "")
    assert len(done.stderr.splitlines()) == 1 and "3.9" in done.stderr
    ast.parse(WORKER.read_text(encoding="utf-8"), feature_version=(3, 6))


def test_it_logs_only_when_asked(start: Start) -> None:
    for env, wanted in (({}, 0), ({"LYRA_WORKER_DEBUG": "1"}, 2)):
        worker = start(**env)
        worker.good("call", "results:echo", input={"query": "hi"})
        worker.bad("call", "results:refused", input={"query": "hi"})
        worker.close()
        logged = worker.errors().splitlines()
        assert len(logged) == wanted
        assert not wanted or ("results:echo" in logged[0] and "ShapeMismatch" in logged[1])


@pytest.mark.parametrize("name", ["closes_sys_stderr", "closes_descriptor_2"])
def test_logging_never_ends_the_worker(start: Start, name: str) -> None:
    worker = start(LYRA_WORKER_DEBUG="1")
    for query in ("one", "two"):
        reply = worker.ask("call", f"noisy:{name}", input={"query": query})
        assert reply["ok"] or query == "two", reply  # closing the descriptor twice is the target's own error


def test_a_target_may_patch_json(start: Start) -> None:
    worker = start()
    for query in ("one", "two"):
        assert contents(worker.good("call", "patched_json:search", input={"query": query})) == [query]


def test_a_yes_or_no_arrives_as_a_number(start: Start) -> None:
    worker = start()
    for answer, correct in (("right", 1), ("another", 0)):
        scores = worker.good("call", "results:judged", kind="evaluate", input={"answer": answer})["scores"]
        assert scores == {"correct": correct, "clear": None} and type(scores["correct"]) is int
