# 01 Eval

- **Claude-runs:** `python scripts/smoke_wheel.py` exits 0. Shown failing first on today's `main`, where the wheel lacks `graphs/*.json` (D3).
- **Claude-runs:** `uv run ruff check . && uv run ruff format --check . && uv run mypy` exits 0; adding an unused import to a new file makes it exit non-zero.
- **Claude-runs:** `uv run pytest -q` still passes all 75 v1 tests.
- **Claude-runs:** after the push, `gh run view` shows every job green on both systems, and `summary` red on a throwaway commit with a failing test (reverted by a new commit, no force push).
- **Claude-runs:** `gh api repos/Ralf090102/lyra-mcp/license --jq .license.spdx_id` prints `MIT` once merged to `main`; before that, GitHub's own license detection is not available, so check the file text.

Edge cases: a checkout path with a space; a machine without `uv` on PATH (the smoke script says so and exits 2).

Done when CI is green on the branch with all six jobs present.
