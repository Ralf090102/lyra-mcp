# 09 The MCP tools

## `compare`
1. New: `runs` (1 to 10, usually 1) and `fresh`.
2. The result gets, for a run with answers, `answers`: how many wait, in how many batches, and what to do next: `Judge them now with next_answers and judge_answers. Best in a fresh agent that hasn't seen this result, since the settings must not be known. Several agents can take a batch each.` Once all are judged, the measures of 06 instead, and the path of the page.
3. `limit_s` over: what was asked is kept, and the result says how much is left and that the same call goes on. It isn't an error any more, even if the baseline isn't finished.
4. Its description says that p is corrected already (01), and that the user should read the page before they rely on the verdict.

## `next_answers(project, batch=None, part=None)`
5. Gives the next batch without labels, or the one with this number: the rules (05), the items, and how many batches are left. `part` with an item's id gives the next piece of a long text.
6. It says what it doesn't say (05, 8): no settings. It has no field that names a row or a run.
7. Nothing waits: it says so, and that `compare` or `lyra answers` shows the result.

## `judge_answers(project, labels, by_user=False)`
8. Takes labels for any items of the newest complete run, all or none. It returns how many are left. The call that brings the last one returns the comparison, as `compare` does.
9. `by_user` changes a label. Its description: only after the user has said in this conversation which answer is labelled wrong, never on your own judgement.
10. Annotated as writing, not destructive.

## Elsewhere
11. The server's instructions name the three in the order in which they are used.
12. Every result stays under 25,000 tokens, which is where Claude Code cuts, and a batch is about 20,000 characters.
13. Nothing in these calls names a path, a program or an environment variable.

**May touch:** `src/lyra/server.py`, `src/lyra/mcp_models.py`, `src/lyra/measure.py`, `tests/unit/test_server.py`, `tests/integration/test_stdio.py`, `scripts/smoke_wheel.py`

**Must not touch:** `src/lyra/engine.py`, `src/lyra/cli.py`, `src/lyra/judging.py`, `src/lyra/answers.py`
