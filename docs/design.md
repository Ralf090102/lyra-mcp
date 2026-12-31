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
| `answers.py` | The answers of a comparison on disk, with the texts that the model was given: writing them, going on with them, and deleting them. |
| `judging.py` | What a judge gets of them, the rules for judging, and what is taken from the judge. |
| `report.py` | A comparison in cells and lines, for the terminal and the page. |
| `page.py` | The page with the answers that decided: one HTML file that runs nothing and loads nothing. |
| `stats.py` | The exact paired test, Holm's correction and Wilson's interval, in plain Python. |
| `results.py` | Saved comparisons, one JSON file each. |
| `runtime/process.py`, `jobs.py` | One worker process per project: starting it, its time limits, and ending its whole process tree. |
| `runtime/http.py` | The same calls against a service. |
| `worker/` | Runs inside the target's Python. Standard library only, Python 3.9 or newer. |
| `server.py`, `mcp_models.py` | The nine MCP tools. |
| `cli.py` | `lyra init`, `check`, `compare`, `answers` and `serve`. |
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

## Answers

A pipeline with a `generate` step makes a **run**, a folder `answers/<project>/<id>/`:

| File | What is in it |
|---|---|
| `run.json` | Written once: what is asked, and the fingerprint of all that the answers depend on, as far as Lyra can see it: the questions, the manifest's parts, the hooks, the commit and what isn't committed. |
| `results.jsonl` | A line for each answer, or for the error in its place. |
| `given.jsonl` | Each text that the model was given, once, under its hash. |
| `batches.json` | Which answers are judged together, in which order, under which ids. |
| `labels.jsonl` | A line for each call that brought labels. |
| `page.html` | Written anew each time the comparison is shown. |

The file `last` beside the runs has the id of the one that was opened last. That is the one to judge and to show, and it needn't be the newest: a run behind a saved result is kept, and can be gone on with later.

1. A comparison looks for a run with the same fingerprint. If there is one, it asks only what is missing in it.
2. Before the target is asked, its process is started anew, so that no answer comes from code that has changed since.
3. An answer whose stage would get exactly what it got in an earlier row is taken over from there.
4. With `--against`, the answers behind the saved result are copied into the run, and are judged again among the new ones.
5. Once every answer is there, they are put into batches in a random order. No batch has the answers of two rows to one question, and one item in ten comes twice. The labels that the user gave to the same answers in an older run move over. Then the project's older runs are deleted, except those behind a saved result.
6. `next_answers` hands out a batch, and `judge_answers` looks up every word that a label quotes. If one label is wrong, as when its words aren't in the answer, the whole call is refused with every reason, and nothing of it is written.
7. Once every answer has a label, `right` and `made up` get their verdicts.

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

The `data` of a `generate` stage is its `answer`, its `documents` if it returns some, and with `output.given` in the manifest, `given`: a list of texts.

`op` is `describe` or `call`. `phase` is where it failed: `import`, `resolve` (a name isn't there), `construct`, `bind`, `call` or `shape`. A `bind` error also holds the function's parameters, a `shape` error the names that were found.

`pid` is the real interpreter's. On Windows the `python.exe` of a virtual environment is a launcher that starts it as a child, so the process that Lyra started can be alive while the interpreter is gone.

## Decisions

- **One worker per project.** Its stages share one process, so the machine-learning libraries load once. The cost: a timeout in one stage drops the other's models too.
- **No retry after a worker dies during a call.** A second try would double a slow failure. A worker that is found dead before the request is sent is replaced.
- **A time limit ends the process.** Python can't stop a thread that is busy in native code.
- **The whole process tree ends with the worker.** Windows: a job object that holds the worker before it runs its first instruction. Elsewhere: a process group.
- **Nothing in a tool call chooses what is launched.** Programs, paths, addresses and headers come from the manifest only.
- **Pipelines are straight lists.** Each step's result goes on under its canonical name. A hook can join two retrievers.
- **Results stay in memory, but for the answers of a comparison.** Neither the lock file nor a saved comparison holds the text of a document or a question. The question set and `answers/` do.
- **A quote decides whether a document is right**, by its letters and digits. Ids change with every new chunking, and quotes survive most of them.
- **Found and silent are never one number.** What a wrong passage costs is the user's call.
- **A verdict needs p ≤ 0.05** in the exact test. Otherwise it is `can't tell`, since a bare table invites a reader to pick the highest number.
- **An error counts for neither side.** Otherwise a baseline that timed out would prove a variant better.
- **The exit code of `--against` counts lost questions** and ignores p. For a RAG that gives the same result every time, a lost question is a fact.
- **A tool call can't replace a saved result or change a question**, and can't set an environment variable. It names a variant of the manifest, or gives arguments.
- **`compare` stops asking after 25 minutes** by default. Claude Code gives up on a tool that says nothing for 30.
- **Claude judges, over MCP, and isn't told which setting an answer comes from.** Lyra calls no model by itself, so it needs no key. A local model that was tried flagged eight of nine answers that rightly said "it isn't there".
- **Made up means a serious addition:** one that somebody could act on. Small ones are counted and never decide.
- **Right is checked against the question's quote, additions against what the model was given.** So an answer can be right and made up at once.
- **The judge copies the words, and Lyra looks for them.** Only `wrong` can't be shown by words.
- **No verdict on answers before all are judged.** Otherwise a judge that stops when the result looks good would decide.
- **A judge's labels don't move to another run; the user's do.** A judge that is a little stricter than the last one would make every change look worse.
- **`given` is never guessed.** It comes from the documents that Lyra passed in or from `output.given`, since a wrong guess would turn the model's sources into inventions.
- **How far the judge can be trusted is measured** by `scripts/judge_check.py`, on public answers that people labelled. The numbers are in `specs/v4/evidence/judge.md` and in a note under every judged comparison. After a change to the rules, or for another judge, run it again.
- **Engine calls never run on the main thread or an event loop's thread.** Otherwise Ctrl+C could interrupt a connector halfway.

The plans and the reasons in full are in `specs/v2/`, `specs/v3/` and `specs/v4/`.
