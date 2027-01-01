# 09 The MCP tools

## `compare`
1. New: `runs` (1 to 10, usually 1) and `fresh`.
2. The result gets, for a run with answers, `answers`: how many wait, the numbers of the batches that still have some, and what to do next: `Judge them now, without asking. Best in fresh agents that haven't seen this result or the settings: give each the project's name and a few of the batch numbers, and tell them to use next_answers and judge_answers only. After that, call compare as before, but without `save` and `fresh`: it asks nothing again and has the verdicts.` (The last sentence was added while building: the last label's result goes to the agent that gave it, not to who asked.) Once all are judged, the measures of 06 instead, and the path of the page.
3. **Time over, for a run that is kept:** no error any more. The result has `unfinished: {rows, asked, of, seconds_each}` and a note that the same call goes on; without a finished first row it has no rows. For pipelines that keep nothing it is as in v3, with the rows in `unfinished: {rows}`. If the same call would start anew or be refused, since it had `fresh` or its result is saved by now, a note says to leave that out.
4. Its description says that p is corrected already (01), that no "probably" can be made of a `can't tell`, and that the user should look at the page before they rely on the verdict.

## `next_answers(project, batch=None, item=None, part=None)`
5. Without more, the first batch in which an item still waits; with `batch`, that one. It gives the rules (05), only the items that still wait, each with `question`, `expected`, `given` and `answer` as fields of their own, and the numbers of the batches that are left.
6. `item`, an id, gives one item, also one that is judged: its texts and its label with who gave it. It is for a label that the user disagrees with. `part` with it gives the next piece of a long text (05, 6).
7. No field names a row, a run or a setting.
8. Nothing waits: it says so, and that `compare` or `lyra answers` shows the result.

## `judge_answers(project, labels, by_user=False)`
9. Takes labels (05) for any items of the newest complete run. It returns how many are left, and which were left out since they had one. The call that brings the last one returns the comparison, as `compare` does.
10. `by_user` changes a label, for a list of whole labels as well. Its description: only after the user has said in this conversation which answer is labelled wrong, never on your own judgement; get the item first.
11. Annotated as writing, not destructive.

## Elsewhere
12. The server's instructions name the three in the order in which they are used.
13. Every result stays under 25,000 tokens, which is where Claude Code cuts, and a batch is about 20,000 characters. An error is cut after 8,000 characters.
14. Nothing in these calls names a path, a program or an environment variable.

**May touch:** `src/lyra/server.py`, `src/lyra/mcp_models.py`, `src/lyra/measure.py`, `tests/unit/test_server.py`, `tests/integration/test_stdio.py`, `scripts/smoke_wheel.py`

**Must not touch:** `src/lyra/engine.py`, `src/lyra/cli.py`, `src/lyra/judging.py`, `src/lyra/answers.py`
