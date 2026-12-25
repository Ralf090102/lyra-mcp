# 10 Orion and WiQAS on v2

Owner's account only: it runs both repos. Read-only towards them.

## Behaviour
1. `lyra init` on each repo, then edits by hand. The edits needed are written down; each that a better draft would have saved becomes a backlog line.
2. **Orion:** `retrieve`, `rerank`, `generate` (a hook, since `AnswerGenerator` needs a config), `search_api` (HTTP, `/api/query`), and the pipeline `query` = retrieve, rerank.
3. **WiQAS:** `retrieve` (with `formatted = false`), `rerank`, `generate` (a hook around `WiQASGenerator`), `evaluate` (a hook around `ragas_fixed.py`, `answer_similarity` only), and the pipelines `query` = retrieve, rerank and `answer_and_score` = generate, evaluate.
4. The manifests and hooks are kept in `examples/orion/` and `examples/wiqas/` with placeholder paths, and the real ones in `~/.lyra/projects/`.
5. `lyra check` passes for both and writes the locks.

## Oracle
`scripts/oracle.py` calls the same functions with the same arguments directly in the target's venv. It imports nothing from Lyra. For retrieve and rerank, Lyra's ids match in the same order and scores within 1e-6.

## Limits
- WiQAS is heavy: at least 8 GB of free memory before it starts, else stop and ask the user to close programs. One target at a time.
- Ollama must be running with `mistral:latest` and `nomic-embed-text` for WiQAS evaluate, and each target's own model for generate. Missing models are reported to the user, not pulled.
- Both repos are clean in `git status` before and after, apart from what was already there.

**May touch:** `examples/`, `scripts/oracle.py`, `tests/integration/test_live_orion.py`, `tests/integration/test_live_wiqas.py`, `specs/backlog.md`

**Must not touch:** `src/`, `pyproject.toml`
