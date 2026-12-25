# 04 HTTP connector

The same stages against a RAG that runs as a service.

## Behaviour
1. `call` sends `POST <url>` with a JSON object: the mapped inputs plus `args`. The reply's JSON goes through `lyra.worker.shape` like any Python result.
2. `${VAR}` in a header is read from the environment at call time. An unset variable is an `InputError` naming the variable and the stage, never its value.
3. Failures: a connection refused or DNS error is `StageFailed(phase="call")` saying the service isn't reachable at that URL; a status of 400 or above is `StageFailed` with the status and the first 2,000 characters of the body; a body that isn't JSON is `ShapeError`; exceeding the time limit is `StageTimeout`.
4. Header values never appear in an error, a warning or a log line, including when the service echoes them back.
5. `describe` returns no parameters and `accepts_extra=True`. `state()` is always `running`; `stop()` does nothing.
6. `cold` is true for the first successful call per stage since Lyra started.

## Decisions
- Standard library `urllib.request`; no new dependency.
- Redirects are refused, so a header with a token can't be sent to another host. No retries. Proxy settings from the environment are ignored for loopback addresses.

## Non-goals
GET requests, streaming replies, starting the service, reading OpenAPI (backlog).

**May touch:** `src/lyra/runtime/http.py`, `tests/unit/test_http_connector.py`

**Must not touch:** `src/lyra/models.py`, `src/lyra/manifest.py`, `src/lyra/errors.py`, `src/lyra/worker/`, `pyproject.toml`
