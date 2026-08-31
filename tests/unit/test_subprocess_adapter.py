"""Exercises run_subprocess_stage against the fake runner fixture.

Uses the current interpreter (sys.executable) to run
tests/fixtures/fake_runner_echo.py — no WiQAS or any real wrapped project
needed, since this only tests the generic subprocess-boundary mechanics.

fake_runner_echo.py is now a long-lived, loop-based process (see its own
docstring) — run_subprocess_stage transparently spawns/reuses a worker
behind the scenes (see core/worker_pool.py), but this file's own
assertions are unchanged in spirit: same public contract
(SubprocessTarget, run_subprocess_stage, the four Subprocess*Error types),
just updated for the fixture's new id-tagged NDJSON protocol and its extra
"pid" field. Worker-lifecycle-specific behavior (reuse across calls,
crash-restart, timeout eviction, concurrency) is covered separately in
test_worker_pool.py, which tests PersistentWorker/the pool directly.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from lyra.core.errors import (
    SubprocessExitError,
    SubprocessLaunchError,
    SubprocessOutputError,
    SubprocessTimeoutError,
)
from lyra.core.subprocess_adapter import SubprocessTarget, run_subprocess_stage

FIXTURE = Path(__file__).parent.parent / "fixtures" / "fake_runner_echo.py"


def _target(**overrides) -> SubprocessTarget:
    defaults = dict(
        interpreter=Path(sys.executable),
        runner_script=FIXTURE,
        cwd=Path.cwd(),
        timeout_s=10.0,
    )
    defaults.update(overrides)
    return SubprocessTarget(**defaults)


def test_happy_path_echo():
    data = run_subprocess_stage(_target(), {"mode": "echo", "query": "hello"})
    assert data["echoed"] == {"mode": "echo", "query": "hello"}
    assert isinstance(data["pid"], int)


def test_ok_false_envelope_raises_output_error():
    with pytest.raises(SubprocessOutputError, match="simulated failure"):
        run_subprocess_stage(_target(), {"mode": "fail"})


def test_bad_json_stdout_raises_output_error():
    with pytest.raises(SubprocessOutputError):
        run_subprocess_stage(_target(), {"mode": "bad_json"})


def test_stray_stdout_before_envelope_raises_output_error():
    # Contract violation: a runner that writes anything before its JSON
    # envelope line produces an unparseable first line — this is exactly
    # why runner scripts must never let library code print to stdout.
    with pytest.raises(SubprocessOutputError):
        run_subprocess_stage(_target(), {"mode": "extra_stdout"})


def test_crash_before_envelope_raises_exit_error():
    # A "crash" payload kills the worker outright (uncaught SystemExit) —
    # run_subprocess_stage retries once against a freshly spawned worker
    # (see its own docstring), which crashes identically, and the final
    # SubprocessExitError from that retry is what propagates.
    with pytest.raises(SubprocessExitError) as exc_info:
        run_subprocess_stage(_target(), {"mode": "crash"})
    assert exc_info.value.returncode != 0
    assert "simulated crash" in exc_info.value.stderr


def test_timeout_raises_timeout_error():
    with pytest.raises(SubprocessTimeoutError):
        run_subprocess_stage(_target(timeout_s=0.5), {"mode": "sleep"})


def test_missing_interpreter_raises_launch_error():
    with pytest.raises(SubprocessLaunchError, match="Interpreter not found"):
        run_subprocess_stage(
            _target(interpreter=Path("Z:/nonexistent/python.exe")), {"mode": "echo"}
        )


def test_missing_runner_script_raises_launch_error():
    with pytest.raises(SubprocessLaunchError, match="Runner script not found"):
        run_subprocess_stage(
            _target(runner_script=Path("Z:/nonexistent/runner.py")), {"mode": "echo"}
        )


def test_utf8_io_encoding_forced_by_default(monkeypatch):
    # Confirmed live: on Windows, a subprocess whose stdio isn't attached
    # to a real console falls back to the system codepage, not UTF-8 —
    # WiQAS's own emoji-laden logging threw UnicodeEncodeError under
    # exactly this setup. Worker spawn must force PYTHONIOENCODING
    # regardless of the caller's own environment.
    import subprocess as subprocess_module

    captured_env = {}
    real_popen = subprocess_module.Popen

    def spy_popen(*args, **kwargs):
        captured_env.update(kwargs.get("env") or {})
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(subprocess_module, "Popen", spy_popen)

    run_subprocess_stage(_target(), {"mode": "echo"})

    assert captured_env.get("PYTHONIOENCODING") == "utf-8"


def test_extra_env_can_override_pythonioencoding(monkeypatch):
    import subprocess as subprocess_module

    captured_env = {}
    real_popen = subprocess_module.Popen

    def spy_popen(*args, **kwargs):
        captured_env.update(kwargs.get("env") or {})
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(subprocess_module, "Popen", spy_popen)

    run_subprocess_stage(
        _target(extra_env={"PYTHONIOENCODING": "cp1252"}), {"mode": "echo"}
    )

    assert captured_env.get("PYTHONIOENCODING") == "cp1252"
