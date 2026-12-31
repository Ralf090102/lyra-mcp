# 03 Kept answers

`src/lyra/answers.py`: a run on disk. It knows nothing of verdicts. `compare` keeps a run if every row's pipeline has an answer step (06); others work as in v3 and keep nothing.

## Where
`<home>/answers/<project>/<id>/`. The id is the time of the start in UTC and four random letters, and anything that isn't of this form is refused before it becomes a path. In it:

| File | Holds |
|---|---|
| `run.json` | written once, at the start: schema, id, start, Lyra's version, the target's commit, the fingerprint by part, the rows with their settings (of the environment only the names), the questions with their quotes, how many answers per question, the seed, the saved result compared with |
| `given.jsonl` | each distinct text that a model was given once, by its hash: with passages, each passage |
| `results.jsonl` | one line for each row, question and number of the answer: v3's `Result`, the answer, the hashes of the texts that were given, the hash of the inputs (02, 4), whether it was taken over, the warnings; or the error, with the answer if only a step after it failed |
| `batches.json`, `labels.jsonl` | what is judged together, and the labels (05) |
| `page.html` | the page (07) |

That is enough to show the comparison again without running anything. No environment variable's value and no header is in it. On Linux only the user can open the folder (mode 0700). The README says that it holds texts of the documents.

## Writing
1. A line is written and flushed to the disk as soon as its question is done, `given` before the line that needs it. If there are two lines for the same row, question and number, the last one counts.
2. **Whether a run is complete is worked out from the lines** and stands in no file: each row has a line, result or error, for every question and number. A row that ended because its first question failed, as v3 ends it, counts as complete too.
3. **Asking holds the project's lock,** one of the operating system that ends with the process, from the first question to the last, and not longer: a server that sits idle holds nothing. A second one that wants to ask gets an `InputError` that says so. Judging (05) has a lock of its own, held for one write.

## Going on
4. **The fingerprint** has a hash for each part: the pipeline; each row's steps with kind, call, url, headers, input, output, arguments and environment; the project's `root`, `python` and environment; the hooks file; the target's commit; its changes that aren't committed, and its files under 1 MB that git neither tracks nor ignores; the questions' keys; the answers per question; the saved result compared with; Lyra's version. Facts and `[answers]` aren't in it.
5. **The newest kept run with the same fingerprint** is taken, even if another one was started after it, and
   - it isn't complete: it goes on. What has a result isn't asked again.
   - it is complete: only what failed is asked again, in a row that ended early all that has no result. Without failures nothing is asked, no process is started, and it is shown with its labels. Above the table: `nothing was asked: this is the run of 12:01. --fresh starts anew`.
   - a new run was asked for: a new run.
6. Any other fingerprint starts a new run. If a run that wasn't complete, or not yet judged, is left behind this way, the caller learns which part differs, for uncommitted changes with the names of the files.
7. **Asking always starts the target's process anew,** also when a run goes on: a process that is already there may have code from before an edit, and its answers would be kept under the new code's fingerprint.
8. **Without git,** the messages of 5 start with `careful:` and says that Lyra can't see whether the code has changed.
9. **A line that broke** at the very end, as after a power cut, is dropped, and its question asked again. One that can't be read elsewhere is an `InputError` with file and line, which says that `--fresh` starts anew. Nothing is repaired in silence.
10. A `run.json` of a newer Lyra is refused, as with saved results.

## Clearing up
11. When a run becomes complete, the project's other runs go, except those that a saved result points to. Not earlier: until then the last complete one is still good. One that can't be deleted now, since a file of it is open, goes the next time. **While any saved result can't be read, nothing is deleted,** and a note says why.
12. Before that, the user's labels in those runs are taken over for the same question, answer and given text (05).
13. **A saved result** (`results.py`) gets `answers`: the id of its run and the name of the row. Files of 0.3.0 have none and stay readable, and 0.3.0 can read those of 0.4.0. If the run is gone, the result still works for what it holds itself, with a note.
14. **Compared with a saved result**, the new run starts with a copy of that row's result lines, as row `before`. Its labels aren't copied (05, 3).

**Known limit:** a changed index, a changed file that git ignores, or another model behind the same name isn't noticed. That is why 5 says when the run is from.

**May touch:** `src/lyra/answers.py`, `src/lyra/results.py`, `src/lyra/git.py`, `src/lyra/lock.py`, `tests/unit/test_answers.py`, `tests/unit/test_results.py`, `tests/integration/test_answers_kept.py`

**Must not touch:** `src/lyra/measure.py`, `src/lyra/engine.py`, `src/lyra/cli.py`, `src/lyra/server.py`
