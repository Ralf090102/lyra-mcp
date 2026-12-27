# Design

Lyra runs the stages of a RAG that somebody else wrote, in that RAG's own Python, and gives them the same names and shapes everywhere. This page is for people who change Lyra. To use it, read the README.

## Parts

| Module | Job |
|---|---|
| `manifest.py` | Reads and checks one TOML file per project. Reports every mistake at once. |
| `scan.py` | Drafts a manifest from a repo's source. Parses it with `ast` and never imports it. |
| `git.py` | Finds the user's own git, never one that lies in the target or the current folder. |
| `lock.py` | What `lyra check` last saw of each stage: parameters, and where in the result each field sits. |
| `engine.py` | Runs stages and pipelines, checks input before anything starts, compares a target with its lock, and keeps the last 20 results for `documents_from`. Everything else runs a target through this only. |
| `questions.py` | Reads and extends a project's question set, and decides whether a document holds a quote. |
| `measure.py` | Runs a question set under the baseline and each variant, and makes the rows, the verdicts and the notes. |
| `stats.py` | The exact paired test, Holm's correction and Wilson's interval, in plain Python. |
| `results.py` | Saved comparisons, one JSON file each. |
| `runtime/process.py`, `jobs.py` | One worker process per project: starting it, its time limits, and ending its whole process tree. |
| `runtime/http.py` | The same calls against a service. |
| `worker/` | Runs inside the target's Python. Standard library only, Python 3.9 or newer. |
| `server.py`, `mcp_models.py` | The seven MCP tools. |
| `cli.py` | `lyra init`, `check`, `compare` and `serve`. |
| `errors.py`, `models.py` | What all of them share: the errors, and what a stage takes and returns. |

## A call

1. The engine reads the manifest again if the file changed, and checks the input's names and types.
2. If the worker process is a new one, the engine asks it for the function's parameters and compares them with the lock.
3. The worker imports the module, builds what `()` asks for once, binds the arguments and calls the function.
4. The worker finds the canonical fields in the result, by the locked mapping or by looking for them, and sends plain JSON back.

## A comparison

1. `Engine.trial` gives one caller the project to itself. Until it ends, every other call that needs the project's process is refused, and the project never has two processes at once.
2. `measure` turns the baseline and each variant into a `Plan`. A mistake in any of them is an error before anything runs.
3. Each row asks every question. Rows with an environment of their own run last, since each needs a new process.
4. A question's result is a rank per document step, counts, scores and a time. Texts are looked at once, for the quotes, and not kept.
5. Every row is judged against the first by the questions that both have: an exact sign-flip test for each measure, corrected for the number of variants that were asked for.

## The worker's protocol

One JSON object per line, over the worker's stdin and stdout. The worker moves both away from the standard descriptors first, so nothing that the target prints can end up in a reply.

```
<- {"ready": true, "python": "3.12.6", "pid": 4711}
-> {"id": 1, "op": "call", "stage": {"kind": "retrieve", "call": "app.search:Retriever().query",
    "input": {"query": "text"}, "hooks": null},
    "input": {"query": "a question"}, "args": {"k": 5}, "mapping": {}, "detect": true}
<- {"id": 1, "ok": true, "data": {"documents": [...], "mapping": {...}, "warnings": []}}
<- {"id": 2, "ok": false, "error": {"phase": "bind", "type": "TypeError", "message": "...", "traceback": "..."}}
```

`op` is `describe` or `call`. `phase` is where it failed: `import`, `resolve` (a name isn't there), `construct`, `bind`, `call` or `shape`. A `bind` error also holds the function's parameters, a `shape` error the names that were found.

`pid` is the real interpreter's. On Windows the `python.exe` of a virtual environment is a launcher that starts it as a child, so the process that Lyra started can be alive while the interpreter is gone.

## Decisions

- **One worker per project.** Its stages share one process, so the machine-learning libraries load once. The cost: a timeout in one stage drops the other's models too.
- **No retry after a worker dies during a call.** A second try would double a slow failure. A worker that is found dead before the request is sent is replaced.
- **A time limit ends the process.** Python can't stop a thread that is busy in native code.
- **The whole process tree ends with the worker.** Windows: a job object that holds the worker before it runs its first instruction. Elsewhere: a process group.
- **Nothing in a tool call chooses what is launched.** Programs, paths, addresses and headers come from the manifest only.
- **Pipelines are straight lists.** Each step's result goes on under its canonical name. A hook can join two retrievers.
- **Results stay in memory.** Neither the lock file nor a saved comparison holds the text of a document or a question. The question set does.
- **A quote decides whether a document is right**, by its letters and digits. Ids change with every new chunking, and quotes survive most of them.
- **Found and silent are never one number.** What a wrong passage costs is the user's call.
- **A verdict needs p ≤ 0.05** in the exact test. Otherwise it is `can't tell`, since a bare table invites a reader to pick the highest number.
- **An error counts for neither side.** Otherwise a baseline that timed out would prove a variant better.
- **The exit code of `--against` counts lost questions** and ignores p. For a RAG that gives the same result every time, a lost question is a fact.
- **A tool call can't replace a saved result or change a question**, and can't set an environment variable. It names a variant of the manifest, or gives arguments.
- **`compare` stops asking after 25 minutes** by default. Claude Code gives up on a tool that says nothing for 30.
- **Engine calls never run on the main thread or an event loop's thread.** Otherwise Ctrl+C could interrupt a connector halfway.

The plans and the reasons in full are in `specs/v2/` and `specs/v3/`.
