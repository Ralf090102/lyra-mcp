# 04 HTTP connector

The same stages against a RAG that runs as a service. Replaces the stub from 02.

## Behaviour
1. `call` sends `POST <url>` with a JSON object: the mapped inputs plus `args`. The reply's JSON goes through `lyra.worker.shape` like any Python result, with the same `mapping` and `detect` rules as the wire format.
2. `${VAR}` in a header is read from the environment at call time. An unset variable is an `InputError` naming the variable and the stage, never its value.
3. Failures: a connection refused or DNS error is `StageFailed(phase="call")` saying the service isn't reachable at that URL; a status of 400 or above is `StageFailed` with the status and the first 2,000 characters of the body; a body that isn't JSON is `ShapeError`; a redirect is `StageFailed` naming the status and the target host. The time limit is a deadline for the whole exchange, so a reply that trickles in also ends in `StageTimeout`.
4. Header values never appear in an error, a warning or a log line, including when the service echoes them back. That covers the parts of a value of 8 or more characters, and the usual escaped spellings. Values under 6 characters aren't hidden: hiding `1` or `en` garbles every message and protects nothing. Known limits: a value that the service breaks off inside its status line or redirect address shows up to there, and an error about a wrong shape in a reply of several MB can take some seconds longer than the time limit.
5. `describe` returns no parameters and `accepts_extra=True`. `state()` is always `running`; `stop()` does nothing and later calls still work, unlike a `PythonConnector` (02): the service isn't Lyra's to end, and the engine turns callers of a stopped project away.
6. `cold` and the choice of time limit follow 02's definition, with the connector's lifetime as the process.

## Decisions
- Standard library `urllib.request`; no new dependency.
- Redirects are refused, so a header with a token can't be sent to another host. No retries. Proxy settings from the environment are ignored for loopback addresses.

## Non-goals
GET requests, streaming replies, starting the service, reading OpenAPI (backlog).

**May touch:** `src/lyra/runtime/http.py`, `tests/unit/test_http_connector.py`

**Must not touch:** `src/lyra/models.py`, `src/lyra/manifest.py`, `src/lyra/errors.py`, `src/lyra/worker/`, `pyproject.toml`
