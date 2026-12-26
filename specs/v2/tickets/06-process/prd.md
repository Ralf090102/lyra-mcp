# 06 Worker processes

`PythonConnector`: starts, uses, limits and stops one worker per project. Replaces the stub from 02.

## Behaviour
1. **Start.** The worker starts on first use, in the target's root, with the manifest's `env` over the current environment, minus what `uv run` and Lyra's own venv add (`VIRTUAL_ENV`, `PYTHONHOME`, `PYTHONPATH`, `UV_*`), plus `PYTHONIOENCODING=utf-8`. No `ready` line within 30 s, or an exit before it, is a `WorkerError` with the end of stderr (D2).
2. **One request at a time** per worker. Waiting and running have separate clocks (D10). The wait may last as long as the limit that applied when the caller arrived; passing it raises `StageTimeout(waited_s=…, ran_s=0)` and leaves the worker alone. The run clock starts when the request is sent.
3. **Run limits.** `cold_timeout_s` or `timeout_s` by 02's definition of cold, decided when the request is sent. A run over its limit kills the worker and raises `StageTimeout`, which says how long it ran and that loaded models were dropped.
4. **Death.** If the worker is found dead before a request is sent, it is restarted once and the request is sent. If it dies during a request, that request fails with `WorkerError` (exit code and end of stderr) and isn't sent again. The next request starts a new worker.
5. **Identity.** Killing or replacing acts on one worker object, never on "the current one", so a late cleanup can't hit a healthy replacement (D5).
6. **Killing takes the whole process tree.** Windows: the worker is created suspended, assigned to a job object with kill-on-close, then resumed (`NtResumeProcess`). Assigning after a normal start misses the real interpreter, which a venv's `python.exe` launches as a child within milliseconds. Elsewhere: a new session and `killpg`.
7. **Idle.** A worker unused for `idle_timeout_s` is stopped; never during a call.
8. **`stop()`** ends the worker within 5 s, a running call included, whose caller gets a `WorkerError` saying it was stopped. It is final: callers waiting for their turn and later ones get a `WorkerError` too, and no new worker starts. It returns when the whole tree is gone, so a replacement never runs beside what it replaces. When Lyra itself is killed, workers end too: by the job object on Windows, and elsewhere by the worker's own watch on stdin (03).
9. **stderr** is read continuously, and the last 8,000 characters are kept; error text holds the last 2,000.
10. **Replies** with a wrong `id`, or lines that aren't JSON, kill the worker and raise `WorkerError`.
11. Worker error replies become `ContractError` (`bind`), `ShapeError` (`shape`) or `StageFailed` (the rest).

## Decisions
- Threads and blocking pipes, as in v1.
- Connectors are called from threads other than the main one, so Ctrl+C never lands inside them: the command line (08) and the server (09) run the engine on worker threads and use `stop()` or `close()` to end a call.
- Windows calls through `ctypes`; no new dependency. The suspended start was tried 10 times on the user's machine: the real interpreter was in the job and died with it every time.

## Non-goals
Several workers per project, sharing a worker between Lyra processes.

**May touch:** `src/lyra/runtime/process.py`, `src/lyra/runtime/jobs.py`, `tests/unit/test_process.py`, `tests/fixtures/process_targets/`

**Must not touch:** `src/lyra/worker/`, `src/lyra/models.py`, `src/lyra/errors.py`, `src/lyra/runtime/connector.py`, `src/lyra/runtime/http.py`, `src/lyra/core/`, `pyproject.toml`
