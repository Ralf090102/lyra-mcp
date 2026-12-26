# 01 Foundation: package, CI, lint, license

## Behaviour
1. **The built package works.** `uv build` makes a wheel that starts in an empty environment (D3). Until 11 removes them, the v1 graph files ship as package data.
2. **Dependencies.** `mcp>=2.1.1,<3` without the `[cli]` extra, `pydantic>=2,<3`. One `dev` dependency group (pytest, pytest-timeout, ruff, mypy) and one `frameworks` group (langchain-core, llama-index-core, numpy). The duplicate `dev` optional extra is removed. `mcp_types`, imported by `server.py`, is either provided by `mcp` itself or declared.
3. **Lint and types.** Ruff (line length 120, rules `E4 E7 E9 F B BLE S110 TRY2 TRY4`) with `ruff format`, and mypy with `disallow_untyped_defs` for new code. Excluded by path, so nobody reformats code that is about to go: `src/lyra/core`, `adapters`, `pipelines`, `registry.py`, `server.py`, `mcp_models.py` and the v1 tests by name (09 and 11 remove the exclusions). Also excluded: `tests/fixtures/scan_repos`, which holds a deliberate syntax error. `src/lyra/worker/` is linted for Python 3.9, so no rule there asks for newer syntax (`zip(strict=)`).
4. **CI** on every PR and on `main`:
   - `lint`: ruff check, `ruff format --check`, mypy.
   - `tests`: ubuntu and windows, Python 3.12 and the newest stable Python that `uv python list` offers.
   - `worker-compat`: ubuntu, tests marked `worker_compat`, which start workers with the interpreter named in `LYRA_COMPAT_PYTHON` (a Python 3.9 from `uv python install`). Without the variable those tests skip.
   - `frameworks`: ubuntu, tests marked `frameworks` with that dependency group.
   - `wheel`: `scripts/smoke_wheel.py` (step 5) on ubuntu and windows.
   - `summary`: one job that fails unless all of the above passed; the only check branch protection will need to name.
   Tests marked `live` need Orion or WiQAS and never run in CI.
   A marker with no tests yet passes with a note, so the jobs can exist before 03 adds tests. v1 tests that assume Windows paths run in the Windows job only, chosen in the workflow and named in a comment; 11 deletes them.
5. **`scripts/smoke_wheel.py`** builds the wheel, installs it in a fresh venv outside the repo, starts `lyra-mcp` over stdio with the MCP SDK's client, lists the tools and exits 0 if there is at least one.
6. **LICENSE**: MIT, copyright 2026 Ralf090102. `pyproject.toml` gets license, readme, authors (handle only, no email), URLs and classifiers.

## Decisions
- GitHub Actions pinned to commit hashes, `permissions: contents: read`, `timeout-minutes` on every job.
- Tests get a 60 s default timeout, so a hung worker fails instead of blocking CI.

## Non-goals
Release automation, coverage targets, Dependabot, branch protection (the user decides at version close).

**May touch:** `pyproject.toml`, `uv.lock`, `LICENSE*`, `.gitignore`, `.github/workflows/`, `scripts/smoke_wheel.py`, `tests/unit/test_packaging.py`

**Must not touch:** `src/`, `specs/v2/plan.md`
