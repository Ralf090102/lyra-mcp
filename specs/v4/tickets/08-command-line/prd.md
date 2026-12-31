# 08 The command line

1. **`lyra compare … --runs N`** (1 to 10) and **`--fresh`**, which starts a new run instead of going on.
2. The progress line counts answers, and says how many were there already.
3. **The table** gets lines for right, made up, small additions and "says it isn't there" once all are judged, and `facts` whenever there are some. Until then, one line under the table: `152 answers wait for a judge. Ask Claude: "Judge the answers of <project>"`.
4. **Ctrl+C** ends after the running question, says how much is kept, and leaves with 1. The same command goes on.
5. **`lyra answers <project> [name]`** shows the newest run, or that of a saved result, as `compare` does, without running anything, and the path of the page. `--json` as with `compare`. It leaves with
   - 0 if it could show the run,
   - 1 if the run was against a saved result, and that got worse (06, 17) or isn't all judged, since nothing judged is no pass,
   - 2 if there is no such run, as other mistakes do.
6. `--json` has all of it, the texts of the answers excluded: they are in the run's folder, which it names.
7. The help of both says that answers and texts of documents are kept, and where.

**May touch:** `src/lyra/cli.py`, `tests/unit/test_cli.py`, `tests/integration/test_compare_cli.py`

**Must not touch:** `src/lyra/measure.py`, `src/lyra/server.py`, `src/lyra/answers.py`
