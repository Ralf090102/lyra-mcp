# 04 Variants, and running one

The manifest names variants; the engine runs a pipeline under them, many times in a row.

## In the manifest
```toml
[variants.wide]
args = { retrieve = { k = 20, enable_mmr = false } }

[variants.strict]
pipeline = "query_strict"                           # other steps than the pipeline that is compared
env = { ORION_RERANKER_SCORE_THRESHOLD = "0.5" }    # over the manifest's `env`
```
- A variant has at least one of the three keys. Names follow the rule for stages; `baseline`, `before` and `now` are taken.
- Problems, found on loading and reported with all others: an unknown pipeline, `args` for a stage that doesn't exist, an argument that `input` fills, `env` in a project without a `call` stage, an unknown key.
- `env` values are taken as they are, as in the manifest's own `env`.

## In the engine
```python
with engine.trial(project, fresh=False) as trial:       # one for a whole comparison
    plan = trial.plan(pipeline, variant=Variant())      # InputError, before any process is needed
    plan.steps, plan.args, plan.env, plan.inputs
    trial.run(plan, input) -> PipelineRun
```
1. **A trial has the project to itself.** While one is open, every other call that needs the project's process, a second trial included, fails at once with a `WorkerError`: a comparison is running, and `stop_project` ends it. `list_projects` still works and shows `busy`; `describe_stage` still answers from the lock. Beat: taking turns, since an edit of the manifest during a long trial would start a second process beside the first.
2. If a call of the project is running when the trial opens, the trial fails at once in the same way. Nobody waits.
3. **`plan`** finds an unknown pipeline, `args` for a stage outside the variant's pipeline, and, where a lock has the signature, arguments the function doesn't take. `args` go over the manifest's, as a run's do. What only the live function can tell shows at the first run.
4. **Never two processes.** `run` keeps the process as long as the environment stays the same. For another environment it ends the process, waits until it is gone, and starts a new one. At the end of the trial, a process with the manifest's environment stays and keeps its models; one with a variant's ends.
5. **`fresh=True`** ends the project's process before the first run, so that code changed since is loaded.
6. **Stopping.** `stop_project` and `engine.close()` end the trial's process. From then on `run` and `plan` raise `TrialStopped`, a `WorkerError` in `errors.py`, also when the stop fell between two runs. A crash or a time limit is something else: `run` returns a failed `PipelineRun` for it, as `run_pipeline` does, and the next `run` starts a process again.
7. **Trial runs aren't kept** for `documents_from`. Otherwise 80 questions would push out the results a client still works with. Their `run_id` is empty.
8. A trial uses the manifest, the hooks and the lock as they were when it opened. The next call after it reads them again.
9. A signature that differs from the lock is the usual warning, on the first run of a plan only.

## Non-goals
- `env` or `pipeline` from a tool call. Other headers or addresses for HTTP stages.
- Knowing about another Lyra process. Each server and each `lyra compare` has processes of its own (09 lists this limit).

**May touch:** `src/lyra/manifest.py`, `src/lyra/engine.py`, `src/lyra/errors.py`, `README.md` (the row for `variants` and its table, which `test_docs.py` asks for), `tests/unit/test_docs.py`, `tests/unit/test_manifest.py`, `tests/unit/test_engine.py`, `tests/integration/test_trials.py`, `tests/toy.py`, `tests/fixtures/toy_rag/`

**Must not touch:** `src/lyra/runtime/`, `src/lyra/worker/`, `src/lyra/server.py`, `src/lyra/cli.py`
