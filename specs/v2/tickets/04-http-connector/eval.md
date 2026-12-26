# 04 Eval

Tests run a real `http.server` on a free loopback port.

- **Claude-runs:** `uv run pytest tests/unit/test_http_connector.py`.
- **Claude-runs:** a body shaped like Orion's `/api/query` reply (`results` with `content`, `score`, `metadata`, no `id`) gives canonical documents with stable derived ids.
- **Claude-runs:** refused connection, 422 with a FastAPI error body, 500, HTML instead of JSON, a reply slower than the limit, a reply sent one byte every 50 ms with a 0.5 s limit, a 302 to another port: each gives the error named in the PRD, and the redirect target receives no request.
- **Claude-runs:** with `ORION_TOKEN=s3cret-value`, the server sees the header, and `s3cret-value` is absent from every error and log line, including a 401 whose body repeats it.

Edge cases: IPv6 loopback, a trailing slash, an empty JSON list, a 5 MB body.

Done when CI is green. The live check against Orion's own API is in 10.
