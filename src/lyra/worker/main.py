"""Lyra's worker: serves the functions of one target over a pair of pipes, run by the target's own interpreter.

One request per line on stdin, one reply per line on stdout, as JSON. Standard library only, nothing imported from Lyra.
This file keeps to syntax that Python 3.6 can read, so that an interpreter which is too old gets told so.
"""

import asyncio
import contextlib
import importlib
import importlib.util
import inspect
import io
import json
import os
import queue
import sys
import threading
import traceback
import warnings
from types import ModuleType
from typing import Any, BinaryIO, Callable, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name: str, path: str) -> ModuleType:
    """Import a file under a name of its own, compiled anew: Python's cache would miss an edit within one second."""
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, path)
        assert spec
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            with open(path, "rb") as source:
                exec(compile(source.read(), path, "exec", dont_inherit=True), module.__dict__)
        except BaseException:
            del sys.modules[name]  # so that the next request tries again
            raise
    return sys.modules[name]


class Worker:
    """Turns request lines into reply lines."""

    def __init__(self) -> None:
        self.shape = load("_lyra_shape", os.path.join(HERE, "shape.py"))
        self.resolve = load("_lyra_resolve", os.path.join(HERE, "resolve.py"))
        self.process = os.getpid()
        self.kept: Dict[str, Any] = {}  # what the `()` in a call built
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.policy: Any = None
        self.heed_policy()

    def enter(self, phase: str) -> None:
        self.phase = phase

    def answer(self, line: bytes) -> bytes:
        reply: Dict[str, Any] = {"id": None, "ok": True}
        self.enter("resolve")
        self.params: List[Dict[str, Any]] = []
        try:
            request = DECODER.decode(line.decode("utf-8"))
            reply["id"] = request["id"]
            reply["data"] = {"describe": self.describe, "call": self.call}[request["op"]](request)
            done = encode(reply)
            log(f"{request['op']} {request['stage']['call']}: ok")
            return done
        except BaseException as error:  # noqa: BLE001 - the target's error, `sys.exit()` included, is the answer
            if isinstance(error, KeyboardInterrupt) or os.getpid() != self.process:
                raise  # in a child the target forked, it ends the child, whose parent wants to know how
            told = self.error(error)
            log(f"request {reply['id']}: {told['type']} during {told['phase']}")
            return encode({"id": reply["id"], "ok": False, "error": told})

    def error(self, error: BaseException) -> Dict[str, Any]:
        """The error as a reply holds it. Reading it can run the target's code, which may raise again."""
        name = type(error).__name__
        try:
            message = str(error)
        except BaseException:  # noqa: BLE001 - target code
            message = "(its text can't be read)"
        try:
            trace = "".join(traceback.format_exception(type(error), error, error.__traceback__))
        except BaseException:  # noqa: BLE001 - "did you mean" looks through the target's objects
            trace = "".join(traceback.format_tb(error.__traceback__)) + name + "\n"
        told: Dict[str, Any] = {"phase": self.phase, "type": name, "message": message, "traceback": trace[-2000:]}
        if self.phase == "bind":
            told["params"] = self.params
        if self.phase == "shape":
            told["shape"] = {"field": None, "path": None, "found": []}
            if isinstance(error, self.shape.ShapeMismatch):
                told["shape"] = {"field": error.field, "path": error.path, "found": error.found}
        return told

    def use_loop(self) -> None:
        """Make the worker's loop current, for clients that take it when they are built. Targets may have closed it."""
        if self.loop is None or self.loop.is_closed():
            self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)

    def heed_policy(self) -> None:
        """Change to the kind of loop a target chose at import, and to the loop it may have been given since."""
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # asking for either is deprecated in some versions
            policy = getattr(asyncio, "get_event_loop_policy", lambda: None)()  # gone in 3.16
            if policy is not self.policy:
                self.policy = policy
                try:
                    self.loop = asyncio.get_event_loop()
                except RuntimeError:
                    self.loop = None
        self.use_loop()

    def function(self, stage: Dict[str, Any]) -> Tuple[Callable[..., Any], inspect.Signature]:
        self.enter("import")
        self.use_loop()
        name = stage["call"].partition(":")[0]
        known = "_lyra_hooks" if name == "hooks" else name
        new = known not in sys.modules
        module = load(known, stage["hooks"]) if name == "hooks" else importlib.import_module(name)
        if new:
            self.heed_policy()
        function = self.resolve.walk(module, stage["call"], self.kept, self.enter)
        return function, self.resolve.signature(function, stage)

    def describe(self, request: Dict[str, Any]) -> Any:
        _, signature = self.function(request["stage"])
        return self.shape.to_json_safe(self.resolve.describe(signature, request["stage"]["input"]))

    def call(self, request: Dict[str, Any]) -> Dict[str, Any]:
        stage = request["stage"]
        function, signature = self.function(stage)
        self.enter("bind")
        arguments = {stage["input"][name]: value for name, value in request["input"].items()}
        arguments.update(request["args"])
        misfit = self.resolve.misfit(signature, arguments)
        if misfit:
            self.params = self.shape.to_json_safe(self.resolve.describe(signature, stage["input"]))["params"]
            raise TypeError(f"{stage['call']} {misfit}")
        self.enter("call")
        result = function(**arguments)
        if inspect.isawaitable(result):
            assert self.loop
            result = self.loop.run_until_complete(result)
        self.enter("shape")
        kind, mapping, notes = stage["kind"], request["mapping"], []
        if inspect.isgenerator(result) or inspect.isasyncgen(result):
            message = f"{stage['call']} streams its result; write a hook that collects it and returns the whole"
            raise self.shape.ShapeMismatch(message, self.shape.RETURNS[kind])
        if request["detect"]:
            mapping, notes = self.shape.detect(kind, result, mapping)
        data, more = self.shape.apply(kind, result, mapping)
        mapping = {field: mapping.get(field) for field in self.shape.FIELDS}
        return {**data, "mapping": mapping, "warnings": notes + more}


# Made here because targets replace `json.dumps` and `json.loads` with faster functions that behave differently.
ENCODER, DECODER = json.JSONEncoder(ensure_ascii=False), json.JSONDecoder()


def encode(message: Dict[str, Any]) -> bytes:
    # Half a surrogate pair, as an error's text may hold, has no UTF-8 form and becomes a question mark.
    return ENCODER.encode(message).encode("utf-8", "replace") + b"\n"


def log(text: str) -> None:
    """Written past `sys.stderr`, which targets close and replace. A line that can't be written is lost."""
    if os.environ.get("LYRA_WORKER_DEBUG") == "1":
        with contextlib.suppress(OSError):
            os.write(2, f"lyra worker: {text}\n".encode("utf-8", "replace"))


def take_pipes() -> Tuple[BinaryIO, BinaryIO]:
    """Keep the pipes to Lyra private. Targets, and the processes they start, get no input, and print to stderr."""
    pipes = [os.dup(0), os.dup(1)]
    requests, replies = os.fdopen(pipes[0], "rb", closefd=False), os.fdopen(pipes[1], "wb", closefd=False)
    for pipe in pipes:
        os.set_inheritable(pipe, False)  # Windows: a copy of a standard descriptor starts out inheritable

    def forget() -> None:
        while pipes:
            os.close(pipes.pop())

    if hasattr(os, "register_at_fork"):
        os.register_at_fork(after_in_child=forget)  # a fork without an exec shares even what isn't inheritable
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.close(null)
    os.dup2(2, 1)
    if isinstance(sys.stdout, io.TextIOWrapper):
        # The process ends without flushing, and a character that can't be encoded shouldn't fail a call.
        sys.stdout.reconfigure(errors="backslashreplace", line_buffering=True)
    return requests, replies


def read(requests: BinaryIO, lines: "queue.SimpleQueue[bytes]") -> None:
    try:
        for line in requests:
            lines.put(line)
    finally:
        os._exit(0)  # Lyra is gone; a call that is still running has nobody to answer


def main() -> None:
    if sys.version_info < (3, 9):
        sys.stderr.write("Lyra needs Python 3.9 or newer in the target, and this is %s\n" % sys.version.split()[0])
        sys.exit(3)
    requests, replies = take_pipes()
    if not getattr(sys.flags, "safe_path", False):
        del sys.path[0]  # this script's folder
    sys.path.insert(0, os.getcwd())
    worker = Worker()
    lines: "queue.SimpleQueue[bytes]" = queue.SimpleQueue()
    threading.Thread(target=read, args=(requests, lines), daemon=True).start()
    line = encode({"ready": True, "python": sys.version.split()[0]})
    while os.getpid() == worker.process:  # a child the target forked may come back here, and must not go on
        replies.write(line)
        replies.flush()
        line = worker.answer(lines.get())


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        os._exit(130)  # at once, whatever threads the target left
