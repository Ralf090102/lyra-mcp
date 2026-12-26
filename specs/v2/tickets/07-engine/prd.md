# 07 Engine and lock

The one module the command line and the MCP server both call.

## Behaviour (`lyra.engine.Engine`)
```python
Engine(home: Path | None = None, connectors: ConnectorFactory | None = None)   # the factory lets tests pass fakes
.projects() -> list[ProjectStatus]                   # broken manifests included, with their problems
.describe(project, stage, live=False) -> StageView   # from the lock when checked, unless live
.run_stage(project, stage, input, args=None, documents_from=None, use_lock=True) -> StageRun
.record_check(project, stage, description, run) -> None   # writes the lock entry; only `lyra check` calls it
.compare(project, stage, description) -> list[str] | None # differences from the lock, in words; None if never checked
.run_pipeline(project, pipeline, input, args=None) -> PipelineRun    # args: {step: {name: value}}
.stop(project) -> bool
.close() -> None                                      # stops every connector in parallel, within 10 s, twice is fine
```
1. **Manifests and locks are read again** when a file's modification time or size changes, checked on each call, so an edit or a `lyra check` in a terminal reaches a running server. Only a change to `python`, `root`, `env`, `hooks`, `idle_timeout_s` or the hooks file's bytes stops the worker, once its current users are done; a manifest that can't be read, perhaps because it is just being saved, leaves it alone; changing `args` keeps loaded models.
2. **Input** is checked against the kind before a worker starts: unknown or missing names, `query`, `answer` and `reference` as text, `documents` as canonical documents. An input the manifest doesn't map is refused too. With a lock, an input bound to a required parameter is required even where the kind makes it optional. Problems are one `InputError` that names each and says what is accepted.
3. **Args** for a run are merged over the manifest's `args` for that run only. A key equal to a mapped parameter is an `InputError`. If a `checked` lock has the signature and the function takes no extra arguments, an unknown name is confirmed with a live describe, since the target may have gained it, and is then a `ContractError` without a call.
4. **Runs** get ids `r1`, `r2`, … and the last 20 full results stay in memory. `documents_from="r1"` feeds that run's documents to a stage. An unknown or expired id is `NotFoundError` listing the ids there are. Giving both `documents` and `documents_from` is an `InputError`.
5. **Pipelines** start from the caller's input and add each step's result under its canonical name, so a reranker's `documents` replace the retriever's. A generate step's `documents` stay in that step's result only: targets often return shortened previews. Every step's missing inputs and unknown arguments are reported before the first step.
6. **A failed step** doesn't raise: `PipelineRun` has `status="failed"`, `failed_step`, `error` (type and full text) and every finished step with its run id (D7). Problems found before the first step do raise.
7. `StageRun` holds `run_id`, `project`, `stage`, `output: StageOutput`, `args` as used, and `warnings`.

## Lock (`lyra.lock`)
`<home>/locks/<project>.json`, written only by `lyra check`:
```json
{"schema": 1, "stages": {"retrieve": {
  "checked_at": "2026-12-25T12:00:00Z", "target_commit": "7af69fa" , "definition": "<hash>",
  "args": {"k": 5}, "params": [Param, ...], "accepts_extra": false, "mapping": {Mapping},
  "sample": {"seconds": 21.0, "documents": 3}}}}
```
- `definition` hashes the stage's `kind`, `call` or `url`, `input`, `output`, and the hooks file's bytes when the call is a hook. `args`, time limits and headers aren't in it, so tuning a value doesn't make a stage `stale`. The lock keeps the `args` used by the check; a `ShapeError` under other args names the ones that differ.
- **Status:** `unchecked` (no entry), `stale` (the definition changed), `checked`.
- **With `checked`,** the locked mapping is used as it is (`detect: false`). If the check saw an empty document list, the item fields that the lock lacks are detected on each run. Whenever `worker_id()` has changed since a stage was last compared, the next run of it first describes it live and compares with the lock (D9): added, removed or changed parameters become a warning on the run, naming them and the check's date. Removed parameters that the call still passes are a `ContractError` anyway.
- **With `unchecked` or `stale`, or `use_lock=False`,** the shape is detected on each run, with a warning to run `lyra check <project>`.
- A manifest's `output` always wins over the lock, field by field.
- A lock file that can't be read counts as `unchecked`, with a warning.
- Written to a temporary file and then renamed; on Windows the rename is retried for up to 2 s while another process has the file open.

## Decisions
- Runs live in memory only; nothing a target returned is written to disk. The lock holds no document text and no query.
- The engine creates connectors lazily; a project with both `call` and `url` stages gets one of each.

**May touch:** `src/lyra/engine.py`, `src/lyra/lock.py`, `tests/unit/test_engine.py`, `tests/unit/test_lock.py`

**Must not touch:** `src/lyra/runtime/`, `src/lyra/worker/`, `src/lyra/manifest.py`, `src/lyra/models.py`, `src/lyra/errors.py`, `src/lyra/pipelines/`, `pyproject.toml`
