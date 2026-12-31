# 03 Kept answers

`src/lyra/answers.py`: a run on disk. It knows nothing of verdicts. `compare` keeps a run if every row's pipeline has an answer step (06); others work as in v3 and keep nothing.

## Where
`<home>/answers/<project>/<id>/`, the id being the time of the start in UTC and four random letters. In it:

| File | Holds |
|---|---|
| `run.json` | schema, id, start, Lyra's version, the target's commit, the fingerprint, the rows with their settings (of the environment only the names), the questions with their quotes, how many answers per question, the seed, what failed with its message, the notes, and `complete`: enough to show the comparison again without running anything |
| `given.jsonl` | each distinct given text once, by its hash |
| `results.jsonl` | one line for each row, question and number of the answer: v3's `Result`, the answer, the hash of what was given, whether it was taken over |
| `batches.json`, `labels.jsonl` | what is judged together, and the labels (05) |
| `page.html` | the page (07) |

No environment variable's value is in them. The README says that they hold texts of the documents.

## Writing
1. A line is written and flushed to the disk as soon as its question is done, `given` before the line that needs it.
2. **A run is complete** when every question was tried in every row as often as it should be. A failure is noted with its message, isn't a result, and doesn't keep the run from being complete.
3. One process writes to a project's runs at a time, by a lock of the operating system that ends with the process. A second one gets an `InputError` that says so.

## Going on
4. **The fingerprint** is a hash over: the pipeline, each row's steps with call, input, output, arguments and environment (values included, so only the hash is kept), the hooks file, the target's commit and its uncommitted changes to tracked files, the questions' keys, the answers per question, the saved result compared with, and Lyra's version. Facts aren't in it.
5. The project's newest run has the same fingerprint, and
   - it isn't complete: it goes on. What is there isn't asked again.
   - it is complete: only what failed is asked again. Without failures nothing is asked, and it is shown as it is, labels included.
   - `fresh` was asked for: a new run.
   The caller learns which, with the time of the start and how many answers were there.
6. Any other fingerprint starts a new run.
7. **A line that broke** at the very end, as after a power cut, is dropped, and its question asked again. One that can't be read elsewhere is an `InputError` with file and line, which says that `fresh` starts anew. Nothing is repaired in silence.
8. A `run.json` of a newer Lyra is refused, as with saved results.

## Clearing up
9. When a run becomes complete, the project's other runs go, except those that a saved result points to. Not earlier: until then the last complete one is still good.
10. **A saved result** (`results.py`) gets `answers`: the id of its run and the name of the row. Files of 0.3.0 have none and stay readable, and 0.3.0 can read those of 0.4.0. If the run is gone, the result still works for what v3 measured, with a note.
11. **Compared with a saved result**, the new run starts with a copy of that row's lines and labels, as row `before`.

**Known limit:** a changed file that git doesn't track, a changed index or another model in Ollama isn't noticed. The message that a run went on says since when, and names `fresh`.

**May touch:** `src/lyra/answers.py`, `src/lyra/results.py`, `src/lyra/git.py`, `tests/unit/test_answers.py`, `tests/unit/test_results.py`, `tests/integration/test_answers_kept.py`

**Must not touch:** `src/lyra/measure.py`, `src/lyra/engine.py`, `src/lyra/cli.py`, `src/lyra/server.py`
