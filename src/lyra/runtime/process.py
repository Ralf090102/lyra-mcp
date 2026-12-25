"""Runs the stages of one project in a worker: the target's own interpreter with `lyra/worker/main.py`."""

from __future__ import annotations

import contextlib
import itertools
import json
import os
import queue
import signal
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from lyra.errors import ContractError, InputError, LyraError, ShapeError, StageFailed, StageTimeout, WorkerError
from lyra.manifest import Manifest, Stage
from lyra.models import Mapping, Param, StageDescription, StageOutput
from lyra.runtime.connector import State
from lyra.runtime.jobs import ProcessTree

SCRIPT = Path(__file__).resolve().parent.parent / "worker" / "main.py"
READY_WITHIN_S = 30.0
KEPT_STDERR = 8000
SHOWN_STDERR = 2000

_worker_ids = itertools.count(1)
_request_ids = itertools.count(1)


class _Unsent(Exception):
    """The worker was gone before the request reached it, so nothing has run."""


def _start(thread: threading.Thread) -> None:
    try:
        thread.start()
    except RuntimeError as error:  # out of threads or memory
        raise WorkerError(f"the worker can't be watched: {error}") from error


def _timer(seconds: float, action: Any, *args: Any) -> threading.Timer:
    timer = threading.Timer(min(seconds, threading.TIMEOUT_MAX), action, args)
    timer.daemon = True  # it must not keep Lyra from ending
    _start(timer)
    return timer


def _environment(manifest: Manifest) -> dict[str, str]:
    """Lyra's own environment without what its venv and `uv run` put there, and the manifest's `env` over it."""
    ours = ("VIRTUAL_ENV", "PYTHONHOME", "PYTHONPATH")
    env = {name: value for name, value in os.environ.items() if name not in ours and not name.startswith("UV_")}
    if sys.prefix != sys.base_prefix:
        scripts = os.path.normcase(os.path.join(sys.prefix, "Scripts" if os.name == "nt" else "bin"))
        folders = env.get("PATH", "").split(os.pathsep)
        env["PATH"] = os.pathsep.join(folder for folder in folders if os.path.normcase(folder) != scripts)
    env["PYTHONIOENCODING"] = "utf-8"
    given = manifest.env.items()
    return env | {name.upper() if os.name == "nt" else name: value for name, value in given}


class _Worker:
    """One worker process, from its start to its end. Nothing here can act on the one that replaces it."""

    def __init__(self, manifest: Manifest) -> None:
        assert manifest.python and manifest.root
        self.id = next(_worker_ids)
        self.warm: set[tuple[str, str | None]] = set()  # the stages that have succeeded here, by name and call
        self.why_ended: Literal["", "stopped", "late"] = ""  # empty while it runs, or when it ended by itself
        try:
            self._tree = ProcessTree([str(manifest.python), str(SCRIPT)], manifest.root, _environment(manifest))
        except (OSError, ValueError) as error:  # ValueError: a name in `env` that no system takes
            raise WorkerError(f"the worker couldn't be started with {manifest.python}: {error}") from error
        self._process = self._tree.process
        self._lines: queue.SimpleQueue[bytes] = queue.SimpleQueue()  # b"" once there won't be another
        self._stderr = b""
        self._watch = threading.Lock()
        self._watched: object = None  # the exchange that a time limit applies to
        self._listener = threading.Thread(target=self._listen, name="lyra-worker-stderr", daemon=True)
        try:
            _start(self._listener)
            _start(threading.Thread(target=self._read, name="lyra-worker-stdout", daemon=True))
        except BaseException:
            self._tree.end()
            raise

    def _read(self) -> None:
        assert self._process.stdout
        with contextlib.suppress(OSError, ValueError), self._process.stdout as replies:
            for line in replies:
                self._lines.put(line)
        self._lines.put(b"")

    def _listen(self) -> None:
        assert self._process.stderr
        with contextlib.suppress(OSError, ValueError), self._process.stderr as errors:
            while piece := errors.read1(65536):  # type: ignore[attr-defined]
                self._stderr = (self._stderr + piece)[-4 * KEPT_STDERR :]  # a character has up to 4 bytes

    def alive(self) -> bool:
        return not self.why_ended and self._tree.running()

    def wait_until_ready(self) -> None:
        line = self.exchange(b"", READY_WITHIN_S)
        with contextlib.suppress(ValueError, TypeError, KeyError):
            if json.loads(line)["ready"] is True:
                self._tree.is_complete()  # the target hasn't started anything yet
                return
        if self.why_ended == "late":
            raise WorkerError(f"the worker didn't get ready within {READY_WITHIN_S:g} s", self.last_words())
        raise self.failure("while it started")

    def exchange(self, line: bytes, within: float) -> bytes:
        """The next line from the worker, after sending it `line`. Empty if it ended instead, by itself or because
        `within` seconds had passed."""
        self._watched = this = object()
        watchdog = _timer(within, self._too_late, this)  # covers the sending too, which can block on a full pipe
        try:
            if line:
                assert self._process.stdin
                self._process.stdin.write(line)
                self._process.stdin.flush()
            return self._lines.get()
        except (OSError, ValueError) as error:  # ValueError: `end` has closed the pipe
            if self.why_ended:
                return b""
            raise _Unsent from error
        except BaseException:  # interrupted: the answer would reach the next caller
            self.end("stopped")
            raise
        finally:
            with self._watch:
                self._watched = None
            watchdog.cancel()

    def _too_late(self, exchange: object) -> None:
        with self._watch:
            if self._watched is not exchange:  # answered while the timer went off
                return
            self.why_ended = self.why_ended or "late"
        self.end("late")

    def end(self, why: Literal["", "stopped", "late"] = "") -> None:
        """End it and all it started, and return when that is gone. Any thread, any number of times."""
        self.why_ended = self.why_ended or why
        self._lines.put(b"")  # whoever waits for a reply needn't wait for the end
        self._tree.end()
        with contextlib.suppress(OSError):
            if self._process.stdin:
                self._process.stdin.close()

    def last_words(self) -> str:
        """The end of what it wrote to stderr."""
        self._listener.join(1.0)
        return self._stderr.decode("utf-8", "replace")[-KEPT_STDERR:][-SHOWN_STDERR:].strip()

    def failure(self, when: str) -> WorkerError:
        """Why there was no usable reply."""
        by_itself = self._tree.ends(within=1.0)
        if self.why_ended == "stopped":
            return WorkerError(f"the worker was stopped {when}")
        self.end()  # whatever it left running
        code = self._process.returncode
        if not by_itself or code is None:
            return WorkerError(
                f"the worker sent something that isn't a reply {when}, so it was ended", self.last_words()
            )
        return WorkerError(f"the worker ended {when} ({_exit_text(code)})", self.last_words())


def _exit_text(code: int) -> str:
    if code < 0:
        with contextlib.suppress(ValueError):
            return f"killed by {signal.Signals(-code).name}"
    return f"exit code {code:#x}" if code > 0xFFFF else f"exit code {code}"


class PythonConnector:
    """The stages of a project with a `root`. One request at a time; any thread may call."""

    def __init__(self, manifest: Manifest) -> None:
        self.manifest = manifest
        self._turn = threading.Lock()  # held by the caller the worker is working for
        self._books = threading.Lock()  # for the fields below; never held while waiting for anything
        self._worker: _Worker | None = None
        self._making = threading.Lock()  # held while a process is started, until `stop` can reach it
        self._busy = False
        self._stopped = False
        self._idle: threading.Timer | None = None

    def describe(self, stage: Stage) -> StageDescription:
        data, _ = self._ask(stage, "describe", {})
        return StageDescription.model_validate(data)

    def call(
        self, stage: Stage, input: dict[str, Any], args: dict[str, Any], mapping: Mapping, detect: bool
    ) -> StageOutput:
        rest = {"input": input, "args": args, "mapping": mapping.model_dump(), "detect": detect}
        data, measured = self._ask(stage, "call", rest)
        return StageOutput.model_validate(data | measured)

    def state(self) -> State:
        with self._books:
            if self._busy:
                return "busy"
            return "running" if self._worker and self._worker.alive() else "stopped"

    def worker_id(self) -> int | None:
        with self._books:
            return self._worker.id if self._worker and self._worker.alive() else None

    def stop(self) -> bool:
        with self._books:
            self._stopped = True
            self._cancel_idle()
        with self._making, self._books:
            worker = self._worker
            running = worker is not None and worker.alive()
        if worker:
            worker.end("stopped")  # if someone else is ending it, this waits for that
        return running

    def _ask(self, stage: Stage, op: Literal["describe", "call"], rest: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
        """The `data` of a reply, and what was measured: seconds, waited, cold."""
        number = next(_request_ids)
        hooks = str(self.manifest.hooks) if self.manifest.hooks else None
        told = {"kind": stage.kind, "call": stage.call, "input": stage.input, "hooks": hooks}
        try:
            line = json.dumps({"id": number, "op": op, "stage": told, **rest}).encode() + b"\n"
        except (TypeError, ValueError, RecursionError) as error:
            raise InputError(f"stage {stage.name!r}: the inputs and args have to be JSON values: {error}") from error
        key = (stage.name, stage.call)
        with self._books:
            worker = self._worker
            warm = op == "call" and worker is not None and worker.alive() and key in worker.warm
        with self._my_turn(stage.timeout_s if warm else stage.cold_timeout_s) as waited:
            worker, reply, ran, cold = self._exchange(line, stage, op, key)
            if not reply and worker.why_ended == "late":
                raise StageTimeout(waited, ran)
            data = _read_reply(reply, number, worker)
            if op == "call":
                worker.warm.add(key)
            return data, {"seconds": ran, "waited": waited, "cold": cold}

    def _exchange(
        self, line: bytes, stage: Stage, op: str, key: tuple[str, str | None]
    ) -> tuple[_Worker, bytes, float, bool]:
        """Sends the request to a live worker: which one, its reply, the seconds it took, and whether it was cold."""
        for _ in range(2):  # a worker may die between being looked at and being written to
            worker = self._live_worker()
            cold = key not in worker.warm
            within = stage.cold_timeout_s if cold or op == "describe" else stage.timeout_s
            started = time.perf_counter()
            try:
                return worker, worker.exchange(line, within), time.perf_counter() - started, cold
            except _Unsent:
                worker.end()  # a venv's `python.exe` still runs for a moment when its interpreter is gone
        raise worker.failure("before it took the request, twice")

    @contextmanager
    def _my_turn(self, limit: float) -> Iterator[float]:
        """Waits until the worker is free and yields how long that took."""
        arrived = time.perf_counter()
        if not self._turn.acquire(timeout=min(limit, threading.TIMEOUT_MAX)):
            raise StageTimeout(time.perf_counter() - arrived, 0)
        try:
            with self._books:
                self._busy = True
                self._cancel_idle()
            yield time.perf_counter() - arrived
        finally:
            try:
                with self._books:
                    self._busy = False
                    if self._worker and self._worker.alive() and self.manifest.idle_timeout_s:
                        with contextlib.suppress(WorkerError):  # no thread for it: then it runs until the next call
                            self._idle = _timer(self.manifest.idle_timeout_s, self._idle_over, self._worker)
            finally:
                self._turn.release()

    def _live_worker(self) -> _Worker:
        """The worker, or a new one if it is gone. Only for the caller whose turn it is."""
        with self._books:
            worker = self._worker
        if worker and worker.alive():
            return worker
        if worker:
            worker.end()  # what it started may still be there
        with self._making:
            with self._books:
                stopped = self._stopped
            if stopped:
                raise WorkerError(f"{self.manifest.name} was stopped before this call could run")
            worker = _Worker(self.manifest)
            with self._books:
                self._worker = worker
        try:
            worker.wait_until_ready()
        except BaseException:  # its "ready" would be taken for the next call's answer
            worker.end()
            raise
        return worker

    def _cancel_idle(self) -> None:
        if self._idle:
            self._idle.cancel()
            self._idle = None

    def _idle_over(self, worker: _Worker) -> None:
        with self._books:
            if self._idle is not threading.current_thread():  # cancelled while it went off
                return
            self._idle = None
            worker.why_ended = "stopped"  # it stays in its place, so that a new call waits for its end
        worker.end("stopped")


def _read_reply(line: bytes, number: int, worker: _Worker) -> Any:
    """The `data` in a reply line. Raises what the worker reported, or WorkerError if this is no reply."""
    reported: LyraError
    try:
        reply = json.loads(line)
        if reply["id"] != number:
            raise ValueError("a reply to something else")
        if reply["ok"]:
            return reply["data"]
        error = reply["error"]
        if error["phase"] == "bind":
            reported = ContractError(error["message"], [Param.model_validate(param) for param in error["params"]])
        elif error["phase"] == "shape":
            reported = ShapeError(error["message"], **error["shape"])
        else:
            reported = StageFailed(error["phase"], error["type"], error["message"], error["traceback"])
    except (ValueError, TypeError, KeyError, RecursionError, ValidationError):
        raise worker.failure("during the call") from None
    raise reported
