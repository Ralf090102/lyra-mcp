# 05 Comparison

`src/lyra/measure.py`: runs a question set under the baseline and each variant, and says what changed.

```python
def measure(engine, project, pipeline: str | None, variants: dict[str, Variant], questions, *,
            limit_s: float | None = None,
            progress: Callable[[str, int, int], None] | None = None) -> Comparison    # (row, done, total)
```

## Before anything runs
1. All plans are made first, in one trial. A mistake in any variant is an `InputError` before the first process starts.
2. `pipeline=None` takes the project's only pipeline that has a `retrieve` or `rerank` step. If there are none or several, that is an `InputError` that lists the pipelines.
3. A question gives a pipeline its `query`, and its `reference` where the pipeline takes one. A question that lacks a reference which one of the plans needs is skipped for all rows, and counted. A pipeline that needs `documents` or `answer` from the caller can't be compared: `InputError`.

## Running
4. The baseline goes first, then the variants without `env` in the order given, then those with one.
5. **Errors.** One at the first question ends that row, which is reported as failed with the error's text; for the baseline, the comparison itself raises it. At a later question, `failed` counts it, and that question is left out of this row's numbers and of its pairs. An error is no evidence that a setting is worse.
6. **Time.** After `limit_s` no further question is started. Rows that aren't complete are left out and named in `unfinished`. If not even the baseline is complete, that is a `LyraError` that says how many questions were done, how many there are and how long one took, and that `lyra compare` in a terminal has no limit, after `stop_project`, since both would load the models.
7. `progress` is called after each question. An exception from it ends the comparison, closes the trial and is passed on. That is how a caller cancels.
8. `TrialStopped` ends the comparison as the time limit does.

## What each row holds
**The last document step** is the last step of kind `retrieve` or `rerank`. What a `generate` step returns as documents never counts: those are often shortened previews.

| Field | Meaning |
|---|---|
| `found` | Of the questions with an answer: how many got a right document from the last document step. With their number and the 95% interval. |
| `silent` | Of the questions without one: for how many the last document step returned nothing. With their number. |
| `found_after` | For each document step, how many questions had a right document after it. |
| `rank` | The mean of 1/rank of the first right document, 0 where there is none. |
| `documents`, `characters` | The averages per question of what the last document step returned: what an answer would have to read. |
| `scores` | The mean of each score of the last `evaluate` step, with the number of questions that have it when some don't. Higher is read as better. |
| `seconds` | The median per question, without cold calls. |
| `failed` | Questions that ended in an error, with the first error's text. |

A pipeline without a document step has only scores, seconds and failed. Rows may have different steps, so `found_after` is by step name.

## Against the baseline
- For `found`, `silent`, `rank` and each score, where both rows have it: the paired difference over the questions that both rows ran, the raw counts `won` and `lost`, the p-value, and the verdict.
- **The correction:** `stats.paired_p`, then `stats.holm` over the variants for one measure at a time. The number of tests is the number of variants **asked for**; one that failed or didn't finish counts with p = 1. Different measures aren't corrected against each other, and a second call starts afresh. Both are said in the docs (09).
- The questions won and lost on `found` and `silent` by name. For each lost one, the step: `retrieve never found it` or `dropped by <step>`.

## Notes, in words
- A `can't tell` on found or silent with only wins or only losses says how many questions changed and how many it takes (`stats.wins_needed`).
- Questions that no row found after any step: the quote may be wrong or cut in two by the chunking, or no setting finds it.
- A set without a question of the second kind: a setting that returns more can't look worse then.
- `characters` more than doubled where found is better: both numbers in one sentence.
- Pairs left out because of an error or a missing score: how many, per row.
- Warnings of the runs, such as a stage that was never checked: each once.

**May touch:** `src/lyra/measure.py`, `tests/unit/test_measure.py`, `tests/integration/test_measure_toy.py`, `tests/toy.py`, `tests/fixtures/`

**Must not touch:** `src/lyra/engine.py`, `src/lyra/questions.py`, `src/lyra/stats.py`, `src/lyra/server.py`, `src/lyra/cli.py`
