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
from typing import Any, BinaryIO, Callable, Dict, Iterable, Iterator, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
NOT_THE_TARGETS = (HERE, os.path.dirname(os.path.abspath(importlib.__file__)))  # frames that would only distract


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


class Loop:
    """An event loop that modules of the target share."""

    def __init__(self, loop: Any, policy: Any) -> None:
        self.loop, self.policy = loop, policy

    def use(self) -> asyncio.AbstractEventLoop:
        """Make it current, and first replace it for everyone if a target has closed it."""
        if self.loop is None or self.loop.is_closed():
            self.loop = (self.policy or asyncio).new_event_loop()
        asyncio.set_event_loop(self.loop)
        return self.loop


def loop_policy() -> Any:
    """What makes this process's loops; None where Python has no policies, as from 3.16 on."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # asking is deprecated since 3.14
        return getattr(asyncio, "get_event_loop_policy", lambda: None)()


def current_loop(policy: Any) -> Any:
    """The loop that is current, if any. Up to 3.13 `asyncio.get_event_loop` would make one, so this looks inside."""
    if sys.version_info < (3, 14):
        return getattr(getattr(policy, "_local", None), "_loop", None)
    try:
        return asyncio.get_event_loop()
    except RuntimeError:
        return None


async def settle(awaitable: Any) -> Tuple[Any, Optional[BaseException]]:
    """The result or the error, as a value: a `SystemExit` would end the thread that runs the loop, with no answer."""
    try:
        return await awaitable, None
    except BaseException as error:  # noqa: BLE001 - raised again by the caller
        return None, error


def frames(stack: Iterable[traceback.FrameSummary]) -> str:
    """The frames that aren't the worker's or those of Python's import, without the marks under each line."""
    kept = [
        (frame.filename, frame.lineno or 0, frame.name, frame.line)
        for frame in stack
        if not frame.filename.startswith("<frozen importlib")
        and os.path.dirname(os.path.normpath(frame.filename)) not in NOT_THE_TARGETS
    ]
    return "".join(traceback.StackSummary.from_list(kept).format())


def story(error: traceback.TracebackException, last: bool = True) -> Iterator[str]:
    """How an error came about: what led to it as Python shows it, then its own frames.

    The type and message of the last one are left out, since the reply has them.
    """
    before, link = error.__cause__, "The above exception was the direct cause of the following exception"
    if before is None and not error.__suppress_context__:
        before, link = error.__context__, "During handling of the above exception, another exception occurred"
    if before is not None:
        yield from story(before, last=False)
        yield f"\n{link}:\n\n"
    own = frames(error.stack)
    if own and not last:
        yield "Traceback (most recent call last):\n"
    yield own
    said = list(error.format_exception_only())
    if last:  # indented lines before the type show where a syntax error is, and notes may follow it
        del said[next(index for index, line in enumerate(said) if not line.startswith(" "))]
    yield from said
    for member in getattr(error, "exceptions", None) or ():  # of an exception group
        yield "\n"
        yield from story(member, last=False)


class Worker:
    """Turns request lines into reply lines."""

    def __init__(self) -> None:
        self.shape = load("_lyra_shape", os.path.join(HERE, "shape.py"))
        self.resolve = load("_lyra_resolve", os.path.join(HERE, "resolve.py"))
        self.process = os.getpid()
        self.kept: Dict[str, Any] = {}  # what the `()` in a call built
        self.shared = Loop(None, loop_policy())
        self.loops: Dict[str, Loop] = {}  # which one each imported module uses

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
            whole = traceback.TracebackException(type(error), error, error.__traceback__)
            trace = "".join(story(whole))
            if str(whole).startswith(message):
                message = str(whole)  # with Python's "Did you mean"
        except BaseException:  # noqa: BLE001 - "Did you mean" looks through the target's objects
            trace = frames(traceback.extract_tb(error.__traceback__))
        trace = trace.rstrip()[-2000:]
        told: Dict[str, Any] = {"phase": self.phase, "type": name, "message": message, "traceback": trace}
        if self.phase == "bind":
            told["params"] = self.params
        if self.phase == "shape":
            told["shape"] = {"field": None, "path": None, "found": []}
            if isinstance(error, self.shape.ShapeMismatch):
                told["shape"] = {"field": error.field, "path": error.path, "found": error.found}
        return told

    def choose_loop(self, before: Any) -> Loop:
        """The loop for what was just imported, and for later modules. Those from before keep theirs.

        `before` was the policy when the import began: a call may have set it, which is no choice of this module.
        """
        policy = loop_policy()
        loop = current_loop(policy)
        if loop is self.shared.loop or loop is None or loop.is_closed():
            if policy is before or type(policy) is type(self.shared.policy):
                return self.shared
            loop = None  # the module chose another kind, and leaves it to us to make one
        self.shared = Loop(loop, policy)
        return self.shared

    def module(self, stage: Dict[str, Any]) -> ModuleType:
        """The module that `call` names, with its loop made current."""
        name = stage["call"].partition(":")[0]
        known = "_lyra_hooks" if name == "hooks" else name
        new, before = known not in self.loops, set(sys.modules)
        self.loop = self.loops.get(known, self.shared)
        self.loop.use()
        policy = loop_policy()
        try:
            module = load(known, stage["hooks"]) if name == "hooks" else importlib.import_module(name)
        finally:  # after a failed import too: the modules it did load stay, and so do their clients
            if new:
                self.loop = self.choose_loop(policy)
                self.loops.update(dict.fromkeys(set(sys.modules) - before, self.loop))
        self.loops[known] = self.loop
        self.loop.use()
        return module

    def function(self, stage: Dict[str, Any]) -> Tuple[Callable[..., Any], inspect.Signature]:
        self.enter("import")
        module = self.module(stage)
        function = self.resolve.walk(module, stage["call"], self.kept, self.enter)
        return function, self.resolve.signature(function, stage)

    def describe(self, request: Dict[str, Any]) -> Any:
        function, signature = self.function(request["stage"])
        described = self.shape.to_json_safe(self.resolve.describe(signature, request["stage"]["input"]))
        return {**described, "doc": self.resolve.docstring(function)}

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
        loop = self.loop.use()  # again, since a constructor may have closed it
        result = function(**arguments)
        if inspect.isawaitable(result):
            if loop.is_running():  # in a thread of the target
                result, error = asyncio.run_coroutine_threadsafe(settle(result), loop).result()
                if error is not None:
                    raise error
            else:
                result = loop.run_until_complete(result)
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


def disinherit_spares() -> None:
    """Windows: the `python.exe` of a venv hands its three pipes on twice, and the spares have no descriptor here.

    A child that gets one would hold Lyra's pipe open after this process has ended.
    """
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.SetHandleInformation.argtypes = (ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong)
        kernel32.GetProcessHandleCount.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
        left = ctypes.c_ulong(0)
        kernel32.GetProcessHandleCount(-1, ctypes.byref(left))  # -1: this process
        # An inherited handle keeps the number it has in Lyra, which is high when Lyra has many. The end of the range
        # is for a handle that is closed meanwhile, and so never found.
        for handle in range(4, 1 << 18, 4):
            left.value -= bool(kernel32.SetHandleInformation(handle, 1, 0))  # HANDLE_FLAG_INHERIT; 0: no such handle
            if not left.value:
                break
        os.set_inheritable(2, True)


def take_pipes() -> Tuple[BinaryIO, BinaryIO]:
    """Keep the pipes to Lyra private. Targets, and the processes they start, get no input, and print to stderr."""
    disinherit_spares()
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
    line = encode({"ready": True, "python": sys.version.split()[0], "pid": os.getpid()})
    while os.getpid() == worker.process:  # a child the target forked may come back here, and must not go on
        replies.write(line)
        replies.flush()
        line = worker.answer(lines.get())


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        os._exit(130)  # at once, whatever threads the target left
