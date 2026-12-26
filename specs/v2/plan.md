---
version: 2
status: building
build: orchestrated
---

# Lyra v2: one generic worker for any RAG

v1 is what shipped by 2026-08-31, before this repo had `specs/`.

## Goal
Wrap a new RAG by writing a short config file, with no Lyra code, and be told by name when a wrapped RAG changes under it.

## Why now
- `orion.retrieval` has failed on every call since Orion's commit `5fb4e94` (2026-09-11) removed two parameters Lyra passes. All 75 unit tests pass, because they fake the target.
- The two hand-written adapter sets (1,001 lines) differ in names, paths and timeouts only, apart from eval.
- A spike on 2026-12-25 ran one 63-line stdlib worker against Orion live (0.799 retrieved, 8.85 reranked, the same as v1's recorded scores), and against toy LangChain and LlamaIndex stores. It named Orion's removed parameter before running the query.

## In scope
1. **Project manifests**: one TOML file per project in `~/.lyra/projects/`; several projects served at once.
2. **Generic Python worker**: one process per project, run by the target's own interpreter, with tunable settings read from the target's real function signatures.
3. **Hooks**: a Python file beside the manifest for targets a manifest can't describe.
4. **HTTP connector**: the same stages against a RAG that runs as a service.
5. **`lyra init`** drafts a manifest from a repo without importing it. **`lyra check`** runs it live and records what it saw.
6. **Drift detection**: a changed signature or result shape is reported by name.
7. **Four stage kinds**: retrieve, rerank, generate, evaluate, so evaluation can sit in a real pipeline.
8. **A smaller MCP surface**: short lists, truncated text, partial results, timings.
9. **Runtime fixes** for every defect listed below.
10. **Project basics**: CI on Windows and Linux, lint, types, license, a rewritten README.
11. **Removal** of the v1 adapters, runners, registry and graphs once results match.

## Defects v2 must close
Each was reproduced on 2026-12-25. The ticket that closes one starts with a test that fails for it.

| # | Defect | Ticket |
|---|---|---|
| D1 | A wrong `input` returns only `Error executing tool run_stage` | 09 |
| D2 | A worker that dies on import returns only its exit code; the cause stays in stderr | 03, 06 |
| D3 | The built wheel has no graph files, so an installed copy can't start | 01 |
| D4 | A result that isn't JSON (a datetime, a numpy number) kills the worker, reloads the models and fails again | 03 |
| D5 | Evicting a crashed worker can kill its healthy replacement during another call | 06 |
| D6 | A pipeline typo shows only after the slow stage has run, as a bare `KeyError` | 02, 07 |
| D7 | A failed second step discards the first step's results | 07, 09 |
| D8 | Any tool call can change which program Lyra launches (`config_override`) | 02, 09 |
| D9 | A target's changed signature is found only by a failing call | 03, 07 |
| D10 | A second caller waits without limit for a busy worker | 06 |

## Non-goals
- Wrapping a RAG with no human or agent input at all. The entry point and the meaning of its arguments have to be confirmed once; `init` drafts and `check` proves.
- Changing anything in a wrapped project's repo.
- Ingestion, indexing or any call meant to write to a target.
- Comparing configs over a question set (v3, `specs/backlog.md`).
- Publishing to PyPI.

## Decisions
- **Manifests live in `~/.lyra/` (or `LYRA_HOME`)**, since they hold machine paths and targets stay untouched. Beat: a `lyra.toml` inside each target.
- **A pipeline is a straight list of steps** wired by canonical names. Beat: v1's edge-list graph, whose branching neither graph used. This removes the wiring format, the ordering algorithm and the cycle check.
- **One worker per project.** Retrieval and reranking share a process, so the ML libraries load once. Cost accepted: a timeout in one stage drops the other's loaded models. Beat: one worker per stage (v1).
- **No retry after a worker dies during a call.** A restart happens only when the worker was already dead before the request was sent. Beat: v1's one retry, which doubled a slow failure.
- **No `set_stage_config`.** Baselines live in the manifest, and every run takes `args` for that run. Beat: hidden state in the server that a later call inherits.
- **`call` constructs with no arguments only** (`pkg.mod:Class().method`). A constructor that needs arguments goes in a hook. Beat: an expression language in TOML.
- **MIT license**, like the user's other public tools.

## Outside checks
- **Oracle for real targets (10):** Lyra's result equals the same function called directly in the target's own venv by a script that imports nothing from Lyra.
- **Strangers' code (12):** a fresh agent that has read only the README wraps a public RAG example neither the user nor Claude wrote, without editing Lyra.

## Release
Closing v2 merges `v2/build` into `main` on the user's word. PyPI is a separate decision, not part of v2.

## Terms
- **Target:** a wrapped RAG project.
- **Manifest:** a target's TOML file.
- **Canonical name:** `query`, `documents`, `answer`, `reference` or `scores`; what stages exchange, whatever the target calls them.
- **Mapping:** where in a target's result each canonical field sits.
- **Lock:** what `lyra check` last saw: signature and mapping.
- **Cold call:** a call of a stage that hasn't yet succeeded in the current worker process; it pays for loading models.
- **Owner's account:** the Claude account that may read Orion and WiQAS.

## Spec review (2026-12-25)
A fresh critic returned 36 points; the surprising ones were checked against the targets and by experiment. All were taken except:
- *Put `args` in the lock's definition hash.* Rejected: tuning `k` would mark a stage stale each time. The lock records the args instead, and a shape error names the ones that differ.
- *Drop the owner's check in 05.* Kept beside the new fixture: it is the only run on real code.

## Amendments
- 2026-12-25 (02, 06, 07): `Connector.stop()` is final and has no `after_current_call`; the engine already waits for a worker's users and never reuses a stopped connector. Found in 07's review: a call waiting during `close()` could start a new worker.
- 2026-12-25 (07): editing `idle_timeout_s` replaces the worker, since a running one would never see it; an unreadable manifest no longer ends the worker, since editors save in steps.
- 2026-12-25 (03): one event loop per worker becomes one per module that sets its own; otherwise a second module's policy cut the first one's clients off. Approved by the user, with a third round for 03, 05 and 06.
- 2026-12-25 (05): the draft words constructor claims as guesses, and the last review judges by the ticket's own rule: a wrong guess may stand, a hidden runner-up may not. Approved by the user.
- 2026-12-25 (06, 08, 09): engine calls never run on the main thread, so Ctrl+C can't interrupt a connector halfway.
- 2026-12-25 (08): `init --force` never overwrites a backup (`.bak`, then `.bak2`), since a second run lost the user's edits; and a stage edited between its description and its call fails and isn't recorded, since the lock got one version's parameters with another's result. Found in 08's reviews.
- 2026-12-25 (07, 08): `StageView` has the stage's `definition`, as `StageRun` has, and `lyra check` compares the two. Comparing parameters before and after the call, tried first, failed every function that changes its own mutable default. Approved by the user, with a fourth round for 08.
- 2026-12-25 (11): it also untracks `.mcp.json`, whose machine paths its own check forbids, and drops the v1 list from `ci.yml`; neither was on its list.
- 2026-12-26 (10): all of WiQAS's stages use the retriever and reranker that its generator builds, and three of them get 300 s. With objects of their own, the models loaded twice and `lyra check` ran out of memory.
- 2026-12-26 (11): the README's first paragraph no longer promises "without code of your own", since both real generators needed a hook.
- 2026-12-26 (09): `list_projects` shows `worker: none` for a project whose stages all have a `url`, and marks such stages `over HTTP`. Found in 12.
- 2026-12-26 (12): the entry of v1 isn't removed by hand; the merge into `main` removes the file that holds it.
- 2026-12-26 (02, 03, 07, 08, 09, 01), from the review of the whole version, each with a test that failed before: git is found by its absolute path for the lock too; an empty list counts only under a telling name, as 02 says; `output.content` alone is enough; ids and scores of array libraries are kept; a reranker's own score wins; sources that were empty at the check are read in full later; a stage with a new `url` is cold again; `lyra check` works with any number of stages; `describe_stage` isn't marked read-only; CI type-checks for Windows.
- 2026-12-26 (02): generated results found two more: fields that only a later document has were dropped, and an object that raises for every attribute got through as an error of its own. Both are fixed, and the generators stay as tests.
- 2026-12-26 (07, 08): `lyra check --signatures` skips a stage that was never checked, where it used to fail. One that can't be loaded still fails, and so does a lock that can't be read. Asked for by the user.
