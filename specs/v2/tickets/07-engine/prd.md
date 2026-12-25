# 07 Engine and lock

The one module the command line and the MCP server both call.

## Behaviour (`lyra.engine.Engine`)
```python
Engine(home: Path | None = None, connectors: ConnectorFactory | None = None)   # the factory lets tests pass fakes
.projects() -> list[ProjectStatus]                   # broken manifests included, with their problems
.describe(project, stage) -> StageView               # definition, current args, tunable params, lock status
.run_stage(project, stage, input, args=None, documents_from=None) -> StageRun
.run_pipeline(project, pipeline, input, args=None) -> PipelineRun    # args: {step: {name: value}}
.stop(project) -> bool
.close() -> None
```
1. **Manifests are read again** when a file's modification time or size changes, checked on each call. A project whose manifest or hooks file changed gets its worker stopped before the next run, so an edit takes effect without restarting the server.
2. **Input** is checked against the kind before a worker starts: unknown or missing names, `query`, `answer` and `reference` as text, `documents` as canonical documents. Problems are one `InputError` that names each and says what is accepted.
3. **Args** for a run are merged over the manifest's `args` for that run only. A key equal to a mapped parameter is an `InputError`. If the lock has the signature and the function takes no extra arguments, an unknown name is a `ContractError` before a worker starts.
4. **Runs** get ids `r1`, `r2`, … and the last 20 full results stay in memory. `documents_from="r1"` feeds that run's documents to a stage. An unknown or expired id is `NotFoundError` listing the ids there are. Giving both `documents` and `documents_from` is an `InputError`.
5. **Pipelines** start from the caller's input and add each step's result under its canonical name, so a reranker's `documents` replace the retriever's. Missing pipeline inputs are reported before the first step.
6. **A failed step** doesn't raise: `PipelineRun` has `status="failed"`, `failed_step`, `error` (type and full text) and every finished step with its run id (D7). Problems found before the first step do raise.
7. `StageRun` holds `run_id`, `project`, `stage`, `output: StageOutput`, `args` as used, and `warnings`.

## Lock (`lyra.lock`)
`<home>/locks/<project>.json`, written only by `lyra check`:
```json
{"schema": 1, "stages": {"retrieve": {
  "checked_at": "2026-12-25T12:00:00Z", "target_commit": "7af69fa" , "definition": "<hash>",
  "params": [Param, ...], "accepts_extra": false, "mapping": {Mapping},
  "sample": {"seconds": 21.0, "documents": 3}}}}
```
- `definition` hashes the stage's `kind`, `call` or `url`, `input`, `output`, and the hooks file's bytes when the call is a hook. `args`, time limits and headers aren't in it.
- **Status:** `unchecked` (no entry), `stale` (the definition changed), `checked`.
- **With `checked`,** the locked mapping is used. After a worker starts, the first run of each stage compares the live signature with the lock (D9): added, removed or changed parameters become a warning on the run, naming them and the check's date. Removed parameters that the call still passes are a `ContractError` anyway.
- **With `unchecked` or `stale`,** the shape is detected on each run, with a warning to run `lyra check <project>`.
- A manifest's `output` always wins over the lock, field by field.
- A lock file that can't be read counts as `unchecked`, with a warning.
- Written to a temporary file and then renamed.

## Decisions
- Runs live in memory only; nothing a target returned is written to disk. The lock holds no document text and no query.
- The engine creates connectors lazily; a project with both `call` and `url` stages gets one of each.

**May touch:** `src/lyra/engine.py`, `src/lyra/lock.py`, `tests/unit/test_engine.py`, `tests/unit/test_lock.py`

**Must not touch:** `src/lyra/runtime/`, `src/lyra/worker/`, `src/lyra/manifest.py`, `src/lyra/models.py`, `src/lyra/errors.py`, `src/lyra/pipelines/`, `pyproject.toml`
