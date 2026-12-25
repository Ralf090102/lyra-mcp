import asyncio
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
from types import ModuleType
from typing import Any, BinaryIO, Callable, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name: str, path: str) -> ModuleType:
    """Import a file under a name of its own."""
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, path)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            del sys.modules[name]  # so that the next request tries again
            raise
    return sys.modules[name]


class Worker:
    """Turns request lines into reply lines."""

    def __init__(self) -> None:
        self.shape = load("_lyra_shape", os.path.join(HERE, "shape.py"))
        self.resolve = load("_lyra_resolve", os.path.join(HERE, "resolve.py"))
        self.kept: Dict[str, Any] = {}  # what the `()` in a call built
        self.loop: Optional[asyncio.AbstractEventLoop] = None

    def enter(self, phase: str) -> None:
        self.phase = phase

    def answer(self, line: bytes) -> bytes:
        reply: Dict[str, Any] = {"id": None, "ok": True}
        self.enter("resolve")
        self.params: List[Dict[str, Any]] = []
        try:
            request = json.loads(line)
            reply["id"] = request["id"]
            reply["data"] = {"describe": self.describe, "call": self.call}[request["op"]](request)
            return encode(reply)
        except KeyboardInterrupt:
            raise
        except BaseException as error:  # noqa: BLE001 - the target's error, `sys.exit()` included, is the answer
            return encode({"id": reply["id"], "ok": False, "error": self.error(error)})

    def error(self, error: BaseException) -> Dict[str, Any]:
        try:
            message = str(error)
        except Exception:  # noqa: BLE001 - target code
            message = "(its text can't be read)"
        trace = "".join(traceback.format_exception(type(error), error, error.__traceback__))
        told: Dict[str, Any] = {
            "phase": self.phase,
            "type": type(error).__name__,
            "message": message,
            "traceback": trace[-2000:],
        }
        if self.phase == "bind":
            told["params"] = self.params
        if self.phase == "shape":
            told["shape"] = {"field": None, "path": None, "found": []}
            if isinstance(error, self.shape.ShapeMismatch):
                told["shape"] = {"field": error.field, "path": error.path, "found": error.found}
        return told

    def function(self, stage: Dict[str, Any]) -> Tuple[Callable[..., Any], inspect.Signature]:
        self.enter("import")
        name = stage["call"].partition(":")[0]
        module = load("_lyra_hooks", stage["hooks"]) if name == "hooks" else importlib.import_module(name)
        if self.loop is None:
            # Here, so that a loop policy set by the target counts and an object built next finds the loop it will use.
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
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
        kind, mapping, warnings = stage["kind"], request["mapping"], []
        if inspect.isgenerator(result) or inspect.isasyncgen(result):
            message = f"{stage['call']} streams its result; write a hook that collects it and returns the whole"
            raise self.shape.ShapeMismatch(message, self.shape.RETURNS[kind])
        if request["detect"]:
            mapping, warnings = self.shape.detect(kind, result, mapping)
        data, more = self.shape.apply(kind, result, mapping)
        mapping = {field: mapping.get(field) for field in self.shape.FIELDS}
        return {**data, "mapping": mapping, "warnings": warnings + more}


def encode(message: Dict[str, Any]) -> bytes:
    return json.dumps(message).encode() + b"\n"


def take_pipes() -> Tuple[BinaryIO, BinaryIO]:
    """Keep the pipes to Lyra private. Targets, and the processes they start, get no input, and print to stderr."""
    pipes = os.dup(0), os.dup(1)
    for pipe in pipes:
        os.set_inheritable(pipe, False)  # Windows: a copy of a standard descriptor starts out inheritable
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.close(null)
    os.dup2(2, 1)
    if isinstance(sys.stdout, io.TextIOWrapper):
        # The process ends without flushing, and a character that can't be encoded shouldn't fail a call.
        sys.stdout.reconfigure(errors="backslashreplace", line_buffering=True)
    return os.fdopen(pipes[0], "rb"), os.fdopen(pipes[1], "wb")


def read(requests: BinaryIO, lines: "queue.SimpleQueue[bytes]") -> None:
    try:
        for line in requests:
            lines.put(line)
    finally:
        os._exit(0)  # Lyra is gone; a call that is still running has nobody to answer


def main() -> None:
    requests, replies = take_pipes()
    sys.path[0] = os.getcwd()
    worker = Worker()
    lines: "queue.SimpleQueue[bytes]" = queue.SimpleQueue()
    threading.Thread(target=read, args=(requests, lines), daemon=True).start()
    line = encode({"ready": True, "python": sys.version.split()[0]})
    while True:
        replies.write(line)
        replies.flush()
        line = worker.answer(lines.get())


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        os._exit(130)  # at once, whatever threads the target left
