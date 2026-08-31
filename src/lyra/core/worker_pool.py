"""Persistent-worker process pool backing run_subprocess_stage.

Replaces the previous spawn-a-fresh-subprocess-per-call model with one
long-lived worker process per (interpreter, runner_script, cwd, extra_env)
combination, kept alive across calls so a wrapped project's own cold-start
cost (model loads, index rebuilds) is paid once per worker lifetime, not
once per stage call. This module has zero knowledge of WiQAS, Orion, or
any other wrapped project — same spirit as subprocess_adapter.py's own
module docstring, which this module sits behind.

Wire protocol (the other half lives in
adapters/_shared/runner_loop.py, executed inside the runner script under
the *target* project's own interpreter): newline-delimited JSON, one
request line in, one response line out, per call —

    -> {"id": <int>, "payload": {...}}
    <- {"id": <int>, "ok": true, "data": {...}}
    <- {"id": <int>, "ok": false, "error": {"type": "...", "message": "..."}}

The "id" round-trips so a mismatched response (protocol desync) is
detectable rather than silently misdelivered to the wrong caller. Calls
against one worker are lock-serialized — no request multiplexing in v1,
since pipeline execution is already fully sequential
(pipelines/executor.py runs one stage at a time) and concurrent MCP tool
calls are a rare, not a hot, path for this tool surface.

On a worker crash (dies mid-call, or the parsed response's id doesn't
match) the worker is killed and evicted; subprocess_adapter.py gets one
bounded retry against a freshly spawned worker before propagating the
failure. On a call timeout the worker is killed and evicted too (its
in-flight request can never be matched to a later response safely) but
NOT retried — a slow call is a property of that specific request, not
necessarily a dead process, and retrying it would just double the wait.

Cleanup: shutdown_all_workers() is idempotent and called both from
server.py's MCP lifespan hook (normal session end) and an atexit hook
(defense in depth for anything that bypasses the lifespan). There is no
guaranteed cleanup on a hard kill (Task Manager "End Task", SIGKILL) — see
Lyra-Roadmap.md's persistent-worker entry for why that's an accepted v1
limitation, not solved here.
"""

from __future__ import annotations

import atexit
import itertools
import json
import os
import queue
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from lyra.core.errors import (
    SubprocessLaunchError,
    SubprocessOutputError,
    SubprocessTimeoutError,
)

if TYPE_CHECKING:
    # Import-cycle avoidance: subprocess_adapter.py imports THIS module at
    # runtime (to delegate to the worker pool), so this module can only
    # reach SubprocessTarget for type-checking, never at runtime.
    from lyra.core.subprocess_adapter import SubprocessTarget

# Bound on how much stderr a worker's continuous drainer thread keeps
# around, so a chatty child can never grow this unbounded across a long
# worker lifetime — only the tail is useful for diagnostics anyway.
_STDERR_TAIL_LIMIT = 8000

_EOF = object()  # sentinel pushed onto a worker's response queue on stdout EOF


@dataclass(frozen=True)
class WorkerKey:
    """Identifies one persistent worker's identity.

    Includes extra_env (not just interpreter/runner_script/cwd): env is
    only captured at a worker's first spawn, so two SubprocessTargets that
    differ only in extra_env must map to distinct workers — otherwise a
    later call's extra_env override would silently never take effect
    against an already-running worker spawned before it existed.
    """

    interpreter: Path
    runner_script: Path
    cwd: Path
    extra_env: tuple[tuple[str, str], ...]

    @classmethod
    def from_target(cls, target: SubprocessTarget) -> WorkerKey:
        return cls(
            interpreter=target.interpreter.resolve(),
            runner_script=target.runner_script.resolve(),
            cwd=target.cwd.resolve(),
            extra_env=tuple(sorted((target.extra_env or {}).items())),
        )


class WorkerCrashedSignal(Exception):
    """Internal signal: the worker process died (or was killed) around
    this call. Carries whatever can be recovered for a SubprocessExitError."""

    def __init__(self, returncode: int | None, stderr_tail: str) -> None:
        super().__init__(f"worker died (returncode={returncode})")
        self.returncode = returncode
        self.stderr_tail = stderr_tail


class PersistentWorker:
    """One long-lived subprocess.Popen, speaking the NDJSON request/
    response protocol described in this module's docstring."""

    def __init__(self, target: SubprocessTarget) -> None:
        self._target = target
        self._proc: subprocess.Popen | None = None
        self._call_lock = threading.Lock()
        self._id_counter = itertools.count()
        self._resp_queue: queue.Queue = queue.Queue()
        self._stderr_tail: list[str] = []
        self._stderr_lock = threading.Lock()

    def start(self) -> None:
        if not self._target.interpreter.exists():
            raise SubprocessLaunchError(f"Interpreter not found: {self._target.interpreter}")
        if not self._target.runner_script.exists():
            raise SubprocessLaunchError(f"Runner script not found: {self._target.runner_script}")

        env = {**os.environ, "PYTHONIOENCODING": "utf-8", **(self._target.extra_env or {})}
        try:
            self._proc = subprocess.Popen(
                [str(self._target.interpreter), str(self._target.runner_script)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                # Explicit encoding on both directions of this long-lived
                # pipe — same rationale subprocess_adapter.py's module
                # docstring documents for the one-shot case: a subprocess
                # not attached to a real console falls back to the system
                # codepage on Windows on both ends, confirmed live twice
                # already in this codebase (child logging, and separately
                # the parent's own decode of captured output).
                encoding="utf-8",
                errors="replace",
                cwd=str(self._target.cwd),
                env=env,
                bufsize=1,  # line-buffered — every print()+flush becomes one read
            )
        except FileNotFoundError as e:
            raise SubprocessLaunchError(str(e)) from e

        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._drain_stderr, daemon=True).start()

    def _read_stdout(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        for line in iter(self._proc.stdout.readline, ""):
            self._resp_queue.put(line)
        self._resp_queue.put(_EOF)

    def _drain_stderr(self) -> None:
        # Needed now that nothing waits on process exit to flush pipes for
        # you (unlike subprocess.run, which drained both pipes itself) —
        # without this, a chatty child could block forever on a full OS
        # pipe buffer the moment nobody's reading stderr.
        assert self._proc is not None and self._proc.stderr is not None
        for line in iter(self._proc.stderr.readline, ""):
            with self._stderr_lock:
                self._stderr_tail.append(line)
                tail_len = sum(len(s) for s in self._stderr_tail)
                while tail_len > _STDERR_TAIL_LIMIT and len(self._stderr_tail) > 1:
                    tail_len -= len(self._stderr_tail.pop(0))

    def _stderr_snapshot(self) -> str:
        with self._stderr_lock:
            return "".join(self._stderr_tail)

    def call(self, payload: dict, *, timeout_s: float) -> dict:
        """Send one request, return the parsed envelope dict (`ok`/`data`
        or `ok`/`error`). Raises SubprocessTimeoutError or WorkerCrashedSignal
        (internal — subprocess_adapter.py translates the latter) on
        failure. Never retries — retry policy lives in
        subprocess_adapter.py, one layer up, where it can be scoped to
        crash-only."""
        assert self._proc is not None and self._proc.stdin is not None
        req_id = next(self._id_counter)
        with self._call_lock:
            if self._proc.poll() is not None:
                raise WorkerCrashedSignal(self._proc.returncode, self._stderr_snapshot())

            try:
                self._proc.stdin.write(json.dumps({"id": req_id, "payload": payload}) + "\n")
                self._proc.stdin.flush()
            except (BrokenPipeError, OSError) as e:
                raise WorkerCrashedSignal(self._proc.poll(), self._stderr_snapshot()) from e

            try:
                item = self._resp_queue.get(timeout=timeout_s)
            except queue.Empty:
                self.terminate()
                raise SubprocessTimeoutError(
                    f"Worker call exceeded {timeout_s}s: {self._target.runner_script.name}"
                ) from None

            if item is _EOF:
                self._proc.wait(timeout=5)
                raise WorkerCrashedSignal(self._proc.returncode, self._stderr_snapshot())

            try:
                envelope = json.loads(item)
            except json.JSONDecodeError as e:
                self.terminate()
                raise SubprocessOutputError(
                    f"Worker stdout was not valid JSON: {e}\nline={item!r}\nstderr={self._stderr_snapshot()!r}"
                ) from e

            if envelope.get("id") != req_id:
                self.terminate()
                raise SubprocessOutputError(
                    f"Worker response id mismatch (protocol desync): "
                    f"expected {req_id}, got {envelope.get('id')!r}"
                )

            return envelope

    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def terminate(self) -> None:
        if self._proc is None:
            return
        if self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait(timeout=5)

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None else None


_pool: dict[WorkerKey, PersistentWorker] = {}
_pool_lock = threading.Lock()


def get_or_create_worker(target: SubprocessTarget) -> PersistentWorker:
    key = WorkerKey.from_target(target)
    with _pool_lock:
        worker = _pool.get(key)
        if worker is not None and worker.is_alive():
            return worker
        worker = PersistentWorker(target)
        worker.start()
        _pool[key] = worker
        return worker


def evict(target: SubprocessTarget) -> None:
    key = WorkerKey.from_target(target)
    with _pool_lock:
        worker = _pool.pop(key, None)
    if worker is not None:
        worker.terminate()


def shutdown_all_workers() -> None:
    """Idempotent — safe to call from both the MCP lifespan hook and the
    atexit safety net below."""
    with _pool_lock:
        workers = list(_pool.values())
        _pool.clear()
    for worker in workers:
        worker.terminate()


def debug_snapshot() -> dict[WorkerKey, int]:
    """Test-only: key -> live worker pid. Never exposed as an MCP tool."""
    with _pool_lock:
        return {key: w.pid for key, w in _pool.items() if w.pid is not None}


atexit.register(shutdown_all_workers)
