# 12 Smoke run on the real setup

Owner's account, on the user's Windows machine, set up the way the user will meet it.

## Steps
1. Install the built wheel as a tool (`uv tool install`), and register it with Claude Code at user scope with an absolute path, replacing the project-scoped v1 entry. The old entry is shown to the user before it is removed. Both changes need the user's yes first.
2. In a **new session**, through the real `mcp__lyra__*` tools: `list_projects`, `describe_stage` and `run_pipeline` on Orion, a second run with other `args`, `documents_from`, and `stop_project`.
3. The same for WiQAS, under the memory limit from 10.
4. **Drift on purpose:** in a throwaway copy of Orion's code, remove a parameter that the manifest passes; `lyra check --signatures` and `run_stage` both name it. The real repo isn't touched.
5. **Other account:** a session on the user's second Claude account starts its own Lyra with its own `LYRA_HOME` holding only the toy RAG, runs one stage, and doesn't list Orion or WiQAS.
6. **Strangers' code:** a fresh agent that gets only the README and a public RAG example written by neither the user nor Claude, which runs without an API key, wraps it. The code is read before it is run and lives in its own folder, and it is downloaded and run only on the user's yes. The agent may not edit Lyra.
7. Kill the server process during a call; no worker is left.

## Limits
Nothing is published. Findings go back to their tickets as fixes with a failing test first, or to the backlog if they are new features.

**May touch:** `specs/v2/evidence/`, `specs/backlog.md`, `examples/`

**Must not touch:** `src/`, `tests/`
