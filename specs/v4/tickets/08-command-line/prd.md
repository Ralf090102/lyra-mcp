# 08 The command line

1. **`lyra compare … --runs N`** (1 to 10) and **`--fresh`**, which starts a new run instead of going on.
2. The progress line counts answers, and says how many were there already.
3. **The table** gets lines for right, made up, small additions and "says it isn't there" once all are judged, and `facts` whenever there are some. Until then, one line under the table: `152 answers wait for a judge. Ask Claude: "Judge the answers of <project>"`.
4. **Ctrl+C** ends at once with 130, as in v3, and the running question is lost. For a run that is kept, one line on stderr says how many answers are there and that the same command goes on. Otherwise it prints nothing, as before.
5. **`lyra answers <project> [name]`** shows the newest complete run, or that of a saved result, as `compare` does, without running anything, and the path of the page. If a newer run isn't complete, it says so. `--json` as with `compare`, and `--allow-lost`.
6. **Both leave with the same code** for the same run:

| The run | Code |
|---|---|
| not against a saved result, and nothing failed | 0 |
| a question failed, or time was over | 1, as in v3 |
| against a saved result: more documents, facts or scores lost than `--allow-lost`, or a score that is `worse` | 1 |
| the same, and all are judged: `right` or `made_up` is `worse` | 1 |
| the same, not all are judged | what the lines above say, and a line on stderr that the answers don't count yet |
| against a saved result, and nothing could be compared | 1, as in v3 |
| no such run, a wrong argument | 2 |

   Facts count as documents do: a question that had them and no longer does is lost.
   A saved result that has facts, against a pipeline that no longer answers: each of them is lost, and a note says so.
7. `--json` has all of it, the texts of the answers excluded: they are in the run's folder, which it names.
8. The help of both says that answers and texts of documents are kept, and where.

   A table that is wider than 80 characters goes on in a second one, and what there is to say of the answers begins one.

**May touch:** `src/lyra/cli.py`, `src/lyra/report.py`, `tests/unit/test_cli.py`, `tests/integration/test_compare_cli.py`, `tests/integration/test_answers_cli.py`

**Must not touch:** `src/lyra/measure.py`, `src/lyra/server.py`, `src/lyra/answers.py`
