# 06 Saved results

Compare the RAG with how it was, after a change to its code, its settings or its index.

## Behaviour
1. **Saving** keeps the baseline of a comparison under a name, in `<home>/results/<project>/<name>.json`. Names follow the rule for stages. It is refused for a baseline with failed questions, and for a name that is taken unless the caller says `replace=True`: a result from before a change can't be made again.
2. **Both saving and comparing against a saved result start the project's process anew** (`fresh`). One that is running may still have the code from before a change. The commit is read at the start of the run.
3. **The file** holds: `schema`, the time, Lyra's version, the target's commit, the pipeline, its steps and arguments, the *names* of the environment variables that were set, and per question its key, the ranks after each document step, the numbers of documents and characters, the scores and the seconds. No query, quote, document text, document id or variable's value. Arguments are in the manifest already, and may hold whatever the user put there.
4. **Comparing against** a saved result makes it the first row, `before`. The baseline as it is now becomes the row `now`, and it and every variant are judged against `before`. The number of tests is the number of variants plus one.
   - Questions are matched by key. Those that only one side has are left out of everything and counted in a note.
   - If no question is left, or the file is missing or can't be read, that is an error that names the saved results there are. It comes before anything runs.
   - Notes say what differs: the commit, the pipeline's steps, arguments by name with both values.
   - `won` and `lost` name the questions, taken from the set as it is now.
   - Questions that `before` found and `now` finds after no step get a note of their own: after another chunking, the quote may be cut in two. The passage is then still there, and the quote needs to be shorter.
5. Saving under the name that is compared against is an error: it would replace the reference with the run it has just judged.
6. Writing is atomic, as for the lock. A result that can't be written is an error after the comparison was made: the caller gets both.

## Interface
In `src/lyra/results.py`: `save(home, project, name, comparison, replace=False)`, `load(home, project, name) -> Saved`, `saved_names(home, project)`. In `measure`: `before: Saved | None = None`, `fresh: bool = False`.

## Non-goals
- A history with charts, automatic saving, comparing two saved results with each other.
- Noticing uncommitted changes or a new index: the user knows what was changed, and names the result after it.

**May touch:** `src/lyra/results.py`, `src/lyra/measure.py`, `src/lyra/lock.py` (only to share its write), `tests/unit/test_results.py`, `tests/unit/test_measure.py`, `tests/integration/test_measure_toy.py`

**Must not touch:** `src/lyra/engine.py`, `src/lyra/server.py`, `src/lyra/cli.py`
