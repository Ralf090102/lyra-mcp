# 06 Worker processes

`PythonConnector`: starts, uses, limits and stops one worker per project.

## Behaviour
1. **Start.** The worker starts on first use, in the target's root, with the manifest's `env` over the current environment, minus what `uv run` and Lyra's own venv add (`VIRTUAL_ENV`, `PYTHONHOME`, `PYTHONPATH`, `UV_*`), plus `PYTHONIOENCODING=utf-8`. No `ready` line within 30 s, or an exit before it, is a `WorkerError` with the end of stderr (D2).
2. **One request at a time** per worker. Waiting for a busy worker counts against the caller's time limit (D10). A caller whose limit passes while waiting gets `StageTimeout(waited_s=…, ran_s=0)`, and the worker is left alone.
3. **Limits.** `cold_timeout_s` applies until a stage has succeeded once in this worker, then `timeout_s`. A call over its limit kills the worker and raises `StageTimeout` that says how long it ran and that loaded models were dropped.
4. **Death.** If the worker is found dead before a request is sent, it is restarted once and the request is sent. If it dies during a request, that request fails with `WorkerError` (exit code and end of stderr) and isn't sent again. The next request starts a new worker.
5. **Identity.** Killing or replacing a worker acts on that worker object, never on "the current one", so a late cleanup can't hit a healthy replacement (D5).
6. **Killing takes the whole process tree**: a job object with kill-on-close on Windows, a new session and `killpg` elsewhere.
7. **Idle.** A worker unused for `idle_timeout_s` is stopped; never during a call.
8. **Shutdown.** `stop_all()` stops every worker within 10 s in total and can be called twice. When Lyra itself is killed, workers end too: by the job object on Windows, and by stdin closing elsewhere.
9. **stderr** is read continuously, and the last 8,000 characters are kept; error text holds the last 2,000.
10. **Replies** with a wrong `id`, or lines that aren't JSON, kill the worker and raise `WorkerError`.
11. Worker error replies become `ContractError` (`bind`), `ShapeError` (`shape`) or `StageFailed` (the rest).

## Decisions
- Threads and blocking pipes, as in v1; the MCP SDK already runs sync tools on threads.
- Windows job objects through `ctypes`; no new dependency.

## Non-goals
Several workers per project, sharing a worker between Lyra processes.

**May touch:** `src/lyra/runtime/process.py`, `src/lyra/runtime/jobs.py`, `tests/unit/test_process.py`, `tests/fixtures/process_targets/`

**Must not touch:** `src/lyra/worker/`, `src/lyra/models.py`, `src/lyra/errors.py`, `src/lyra/runtime/connector.py`, `src/lyra/core/`, `pyproject.toml`
