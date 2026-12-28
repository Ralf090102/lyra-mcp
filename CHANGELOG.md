# Changelog

## 0.3.0

Lyra can now say whether a change makes a RAG better.

- **`lyra compare`** asks a project's own questions as it is and under each change, and gives a verdict on each: `better`, `worse` or `can't tell`. `--save` and `--against` compare with an earlier version, with an exit code for CI.
- **Two new tools:** `compare` and `add_questions`.
- **New files** in `~/.lyra`: `questions/`, with a quote from the right passage for each question, and `results/`.
- **`[variants.<name>]`** in the manifest names a change: arguments, another pipeline, or environment variables.
- `list_projects` shows a project's variants and the size of its question set, and `lyra check` counts its questions.
- Results explain themselves: the arguments that were used, how many documents a step was given, and the function's docstring in `describe_stage`.

Manifests and locks of 0.2.0 work as they are.

## 0.2.0

One worker for any RAG, described by a config file, in place of a hand-written adapter per project.

### What a v1 user has to change

- **The wrapped projects.** The built-in WiQAS and Orion stages are gone. Run `lyra init <repo>`, edit the draft, and run `lyra check <name>`. A stage of your own (a `Stage` class, its runner script and its entry in the registry) becomes a `[stages.<name>]` table, plus a hook if its runner did more than call one function.
- **The graph.** `LYRA_GRAPH_PATH` and the JSON graphs are gone. A pipeline is a list of steps in the manifest, and one server has all projects.
- **The environment variables.** `WIQAS_*` and `ORION_*` are gone. The manifest has `root` and `python`.
- **The registration.** `lyra-mcp` still starts the server, and `lyra serve` does the same. Drop the old variables from the entry.
- **The tools:**

| v1 | v2 |
|---|---|
| `list_stages` | `list_projects`, then `describe_stage` for one stage |
| `get_stage_config` | `describe_stage` |
| `set_stage_config` | gone: put lasting values under `args` in the manifest, and others in a run's `args` |
| `run_stage(stage_id, input, config_override)` | `run_stage(project, stage, input, args)` |
| `run_pipeline(external_inputs)` | `run_pipeline(project, pipeline, input, args)` |

- **Names.** Every project takes and returns `query`, `documents`, `answer`, `reference` and `scores`, whatever its own functions call them.

### New

- `lyra init`, `lyra check` and `lyra check --signatures`.
- Generate and evaluate stages, hooks, and stages that ask a service over HTTP.
- A change in a function's parameters or result is reported by name.
- `documents_from` hands a run's documents to the next stage in full.
- `stop_project` frees a project's memory.
- Linux is supported.

### Fixed

- The installed package could not start, because its graph files were missing.
- Errors reach the client with their cause: wrong input, a RAG that can't be imported, a process that died.
- A result that isn't plain JSON, such as a date or a numpy number, no longer ends the process.
- A failed step no longer discards the results of the steps before it.
- A call that waits for a busy process has a time limit.
- A tool call can no longer change which program is started.

## 0.1.0

Typed stages for two projects behind an MCP server, each with an adapter of its own.
