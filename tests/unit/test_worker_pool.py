"""Exercises core/worker_pool.py directly (not through run_subprocess_stage
— see test_subprocess_adapter.py for that layer). Uses the current
interpreter against tests/fixtures/fake_runner_echo.py, same as
test_subprocess_adapter.py.

Every worker started here is killed by tests/unit/conftest.py's autouse
_reset_worker_pool fixture, before AND after each test — so tests don't
need to worry about leaking processes or bleeding state into each other.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest

from lyra.core.errors import SubprocessOutputError, SubprocessTimeoutError
from lyra.core.subprocess_adapter import SubprocessTarget
from lyra.core.worker_pool import (
    WorkerCrashedSignal,
    debug_snapshot,
    get_or_create_worker,
    shutdown_all_workers,
)

FIXTURE = Path(__file__).parent.parent / "fixtures" / "fake_runner_echo.py"


def _target(**overrides) -> SubprocessTarget:
    defaults = dict(
        interpreter=Path(sys.executable),
        runner_script=FIXTURE,
        cwd=Path.cwd(),
        timeout_s=5.0,
    )
    defaults.update(overrides)
    return SubprocessTarget(**defaults)


def test_same_target_reuses_the_same_worker():
    target = _target()
    w1 = get_or_create_worker(target)
    r1 = w1.call({"mode": "echo"}, timeout_s=target.timeout_s)
    w2 = get_or_create_worker(target)
    r2 = w2.call({"mode": "echo"}, timeout_s=target.timeout_s)

    assert w1 is w2
    assert r1["data"]["pid"] == r2["data"]["pid"]
    assert len(debug_snapshot()) == 1


def test_different_target_gets_an_isolated_worker():
    target_a = _target(cwd=Path.cwd())
    target_b = _target(cwd=Path.cwd().parent)

    worker_a = get_or_create_worker(target_a)
    worker_b = get_or_create_worker(target_b)

    assert worker_a is not worker_b
    assert worker_a.pid != worker_b.pid
    assert len(debug_snapshot()) == 2


def test_crash_signals_and_next_lookup_gets_a_fresh_worker():
    target = _target()
    worker1 = get_or_create_worker(target)
    pid1 = worker1.pid

    with pytest.raises(WorkerCrashedSignal):
        worker1.call({"mode": "crash"}, timeout_s=target.timeout_s)

    assert not worker1.is_alive()

    # get_or_create_worker self-heals: a dead pool entry is transparently
    # replaced, no explicit evict() required (subprocess_adapter.py's own
    # retry path does call evict() too, but that's belt-and-suspenders,
    # not load-bearing for this self-healing property).
    worker2 = get_or_create_worker(target)
    assert worker2.pid != pid1
    assert worker2.call({"mode": "echo"}, timeout_s=target.timeout_s)["ok"] is True


def test_timeout_kills_and_evicts_the_worker():
    target = _target(timeout_s=0.3)
    worker1 = get_or_create_worker(target)
    pid1 = worker1.pid

    with pytest.raises(SubprocessTimeoutError):
        worker1.call({"mode": "sleep"}, timeout_s=target.timeout_s)

    assert not worker1.is_alive()

    worker2 = get_or_create_worker(target)
    assert worker2.pid != pid1


def test_response_id_mismatch_raises_output_error_and_kills_worker():
    target = _target()
    worker = get_or_create_worker(target)

    with pytest.raises(SubprocessOutputError, match="mismatch"):
        worker.call({"mode": "wrong_id"}, timeout_s=target.timeout_s)

    assert not worker.is_alive()


def test_shutdown_all_workers_terminates_live_processes():
    target = _target()
    worker = get_or_create_worker(target)
    assert worker.is_alive()

    shutdown_all_workers()

    assert not worker.is_alive()
    assert debug_snapshot() == {}


def test_concurrent_calls_to_the_same_worker_serialize_without_interleaving():
    target = _target()
    worker = get_or_create_worker(target)

    n_threads = 8
    results: list[tuple[int, dict]] = []
    results_lock = threading.Lock()

    def call_once(i: int) -> None:
        envelope = worker.call({"mode": "echo", "who": i}, timeout_s=target.timeout_s)
        with results_lock:
            results.append((i, envelope))

    threads = [threading.Thread(target=call_once, args=(i,)) for i in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert len(results) == n_threads
    for i, envelope in results:
        # Each response's echoed payload must match the SAME thread's own
        # request, not some other thread's — proves calls were genuinely
        # serialized (one full write+read cycle at a time) rather than
        # interleaved on the shared pipe.
        assert envelope["ok"] is True
        assert envelope["data"]["echoed"]["who"] == i
    # Same worker handled every call — no extra spawns from the concurrency.
    assert len(debug_snapshot()) == 1
