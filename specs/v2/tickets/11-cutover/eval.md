# 11 Eval

- **Claude-runs:** `git grep -nE "WIQAS_|ORION_REPO|LYRA_GRAPH_PATH|D:\\\\GitHub|worker_pool|STAGE_REGISTRY" -- . ':!specs' ':!CHANGELOG.md'` finds nothing.
- **Claude-runs:** the full test suite, lint, types and `scripts/smoke_wheel.py` pass; the number of v2 tests is the same as before the deletion.
- **Claude-runs:** every command in the README is run as written, in a fresh clone with a temporary `LYRA_HOME`, and its output matches what the README shows.
- **Claude-runs:** every key in the manifest reference exists in `lyra.manifest`, and every key there is in the reference; a test keeps it so.
- **Claude-runs:** every error message quoted under troubleshooting is found in the source.
- **User-checks:** the user reads the README's first screen and says whether it describes the tool.

Done when CI is green and the README run-through is pasted as evidence.
