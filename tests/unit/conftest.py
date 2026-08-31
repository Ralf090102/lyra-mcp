"""Unit-test-wide fixtures.

Autouse pool reset: core.worker_pool holds a process-wide singleton
(_pool), so without this, tests that use the same SubprocessTarget (same
interpreter/runner_script/cwd/extra_env) would silently share a live
worker process across test functions, order-dependently. Every worker
started by a test is killed and the pool is cleared both before and after
each test, so each test starts from — and leaves behind — a clean slate.
"""

from __future__ import annotations

import pytest

from lyra.core.worker_pool import shutdown_all_workers


@pytest.fixture(autouse=True)
def _reset_worker_pool():
    shutdown_all_workers()
    yield
    shutdown_all_workers()
