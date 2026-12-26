# 07 `lyra compare`

```
lyra compare <project> [<pipeline>] [--with VARIANT]... [--save NAME [--replace]] [--against NAME]
             [--allow-lost N] [--json]
```

## Behaviour
1. The pipeline may be left out, as `measure` allows.
2. Without `--with`, only the baseline is measured: how good is the RAG now, and which questions does it miss? `--with` takes names of the manifest's variants and can be given more than once.
3. **Output:**
```
orion, pipeline query: 80 questions with an answer, 20 without

          found            after retrieve  silent    rank  characters  seconds
baseline  62 of 80  67-85%             71  20 of 20  0.74        1240      0.4
strict    70 of 80  78-93%             71  19 of 20  0.81        1610      0.4

strict against baseline
  found   better      8 won, 0 lost  p = 0.008
  silent  can't tell  0 won, 1 lost  p = 1
  rank    better                     p = 0.012

  won   Why would a cat bite me?
  lost  What does Prince cost per month?   no longer silent

Notes
  silent: 1 question changed; 6 would be needed.
```
   Without `--with`, the missed questions are listed, each with the step that lost it, in the words of `measure`. At most 20 questions per list, then `and 12 more`. A table with two document steps fits into 80 columns with names of up to 8 characters.
4. **Progress** goes to stderr as one line that is rewritten, and only when stderr is a terminal: `strict 34 of 100`.
5. **Exit codes:**
   - 0: every row is complete, and with `--against` nothing was lost beyond what is allowed.
   - 1: a row failed or has failed questions; or, with `--against`, `now` lost more than `--allow-lost` questions on found and silent, counted together (default 0). For a pipeline without a document step, `--against` gives 1 when a score's verdict is `worse`.
   - 2: it can't be run. 130: Ctrl+C, as for the other commands, with nothing more printed.

   The gate on found and silent counts lost questions and takes no notice of the p-value: for a RAG that gives the same result every time, a lost question is a fact about that question.
6. `--save` with `--against` under the same name is refused, and so is a taken name without `--replace`.
7. `--json` prints one JSON object with everything a `Comparison` holds, and nothing else on stdout.
8. No question set: exit 2, with the path of the file to write and an example of two questions.
9. It works with a pipeline that has only scores, and with an HTTP project.
10. `lyra check` names a question set it can't read as a failure, and otherwise says how many questions there are.

The rules of the other commands hold: what is imported when, Ctrl+C, output that can't be encoded, a closed pipe.

**May touch:** `src/lyra/cli.py`, `README.md` (only a message that `test_docs.py` compares), `tests/unit/test_cli.py`, `tests/integration/test_compare_cli.py`

**Must not touch:** `src/lyra/engine.py`, `src/lyra/measure.py`, `src/lyra/server.py`
