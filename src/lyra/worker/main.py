import importlib
import importlib.util
import inspect
import io
import json
import os
import queue
import sys
import threading
from types import ModuleType
from typing import Any, BinaryIO, Dict, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name: str, path: str) -> ModuleType:
    """Import a file under a name of its own."""
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, path)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


class Worker:
    def __init__(self) -> None:
        self.shape = load("_lyra_shape", os.path.join(HERE, "shape.py"))
        self.resolve = load("_lyra_resolve", os.path.join(HERE, "resolve.py"))

    def answer(self, line: bytes) -> bytes:
        request = json.loads(line)
        data = {"describe": self.describe, "call": self.call}[request["op"]](request)
        return json.dumps({"id": request["id"], "ok": True, "data": data}).encode() + b"\n"

    def function(self, stage: Dict[str, Any]) -> Any:
        name = stage["call"].partition(":")[0]
        module = load("_lyra_hooks", stage["hooks"]) if name == "hooks" else importlib.import_module(name)
        return self.resolve.walk(module, stage["call"])

    def describe(self, request: Dict[str, Any]) -> Any:
        stage = request["stage"]
        return self.resolve.describe(inspect.signature(self.function(stage)), stage["input"])

    def call(self, request: Dict[str, Any]) -> Dict[str, Any]:
        stage = request["stage"]
        function = self.function(stage)
        arguments = {stage["input"][name]: value for name, value in request["input"].items()}
        result = function(**arguments, **request["args"])
        mapping, warnings = self.shape.detect(stage["kind"], result, request["mapping"])
        data, more = self.shape.apply(stage["kind"], result, mapping)
        return {**data, "mapping": mapping, "warnings": warnings + more}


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
    line = json.dumps({"ready": True, "python": ".".join(map(str, sys.version_info[:3]))}).encode() + b"\n"
    while True:
        replies.write(line)
        replies.flush()
        line = worker.answer(lines.get())


if __name__ == "__main__":
    main()
