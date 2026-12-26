# 06 Eval

Real processes, on Windows and Linux in CI. Limits in tests are fractions of a second.

- **Claude-runs:** `uv run pytest tests/unit/test_process.py`.
- **Claude-runs (D5):** worker A dies, B replaces it and is busy with a call, then A's cleanup runs: B's call succeeds. The same steps against v1's `worker_pool` fail, shown once.
- **Claude-runs (D10):** with the worker busy for 2 s, a caller with a 0.3 s limit gets `StageTimeout` in under 1 s with `ran_s == 0`, and the first call still succeeds. A caller that waits 0.5 s of a 0.8 s limit and then runs 0.5 s succeeds.
- **Claude-runs:** stage A's success leaves stage B cold: B's first call gets `cold_timeout_s`.
- **Claude-runs (D2):** a target whose module raises `ImportError("no module named torch_xyz")` gives an error whose text contains `torch_xyz`; an interpreter that exits at once gives its stderr.
- **Claude-runs:** started through a venv's `python.exe`, the process that reports `os.getpid()` is in the job object (Windows) or the session (Linux).
- **Claude-runs:** a target that starts a child process and hangs: after the timeout neither is running. After `kill -9` or `TerminateProcess` on the Lyra process **during a call**, no worker is running 5 s later.
- **Claude-runs:** a worker killed between calls is replaced, and the call succeeds; one killed during a call gives one `WorkerError`, and a counter shows one attempt.
- **Claude-runs:** 20 threads making 200 mixed calls (good, raising, timing out) against one project: every caller gets its own answer or its own error, and no process is left after `stop()`.
- **Claude-runs:** `VIRTUAL_ENV` and `PYTHONPATH` set in the parent don't reach the target; the manifest's `env` does.

Edge cases: a root with spaces and non-ASCII letters, 1 MB of stderr during one call, `idle_timeout_s = 0`, a stop during a call, while the worker starts, and before the first call.

Done when CI is green on both systems, three runs in a row.
