# 09 Eval

Tests go through the MCP SDK's client over stdio against the real server process, with the toy RAG as the project. In-process calls alone don't count: both v1 bugs in this area showed only over the protocol.

- **Claude-runs:** `uv run pytest tests/unit/test_server.py tests/integration/test_stdio.py`.
- **Claude-runs (D1):** `run_stage` with `{"q": "x"}` returns an error naming `q` as unknown and `query` as missing. Shown failing first on v1's server.
- **Claude-runs (D2):** a target that can't import returns the import error's own text to the client.
- **Claude-runs (D7):** a pipeline whose rerank fails returns `status: "failed"`, the error, and a run id that then works in `documents_from`.
- **Claude-runs (D8):** `args` with `python`, `root`, `call`, `url` or `hooks` never changes what is launched; with a lock, each is refused as an unknown argument. A test asserts the launched command line.
- **Claude-runs:** returned data matches the output schema the server advertises, for every tool, checked with a JSON Schema validator, and each schema has named properties.
- **Claude-runs:** with two projects of four stages each, `list_projects` is under 2,000 characters, and `describe_stage` for the toy retrieve is under 1,500. v1's `list_stages` was 7,363 for two stages.
- **Claude-runs:** the server starts with an empty home, with a broken manifest, and with `LYRA_HOME` pointing nowhere.
- **Claude-runs:** the server started with a plain `Popen`, a 30 s call in flight, only its stdin closed: server and worker are gone within 10 s. The SDK's client isn't used here, since it kills the tree itself after 2 s.

Edge cases: `max_chars=0`, a truncated document fed back, an answer in Filipino and Japanese, two tool calls at once on one project.

Done when CI is green on both systems.
