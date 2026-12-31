# 06 Answers in `compare`

`measure` keeps a run (03) if every row's pipeline has an answer step. If only some have one, it keeps none, and a note names the rows that lack it. The function that shows a run again from the disk is the same that shows a new one, so both say the same.

## Asking
1. `runs`, 1 to 10, is how often each question is asked in each row. The usual number is 1.
2. v3's measures (found, silent, documents, characters) come from the first answer's run through the pipeline. Scores of an `evaluate` stage are the mean over a question's answers.
3. Answers are taken over (02) between rows, for the answer with the same number.
4. `limit_s` over, Ctrl+C, a cancelled call or a crash: the run stays, and the message says that asking the same again goes on, and how much is left.
5. The project's name and the number of answers that were kept from before stand in a note: `went on with the run of 12:01: 80 of 324 answers were there. --fresh starts anew`.

## Measures

| Measure | Of which questions | Value of an answer | Verdict |
|---|---|---|---|
| `right` | with an answer | 1 if `right` | yes, more is better |
| `made_up` | all | 1 if at least one addition is serious | yes, less is better |
| `facts` | those with `facts` | 1 if it has them all (04) | no; a count |
| small additions | all | the number of answers with small ones only | no; a count |
| `not_there` | without an answer | 1 if `not_there` | no; a count |

6. **A question's value is the mean over its answers**, so that several answers never count as several questions. With one answer the table shows `61 of 84` and v3's interval, with more a percentage without an interval.
7. **Right and made up get verdicts as in v3:** the exact test on the differences by question, corrected for the number of variants. Not corrected for the number of measures; `docs/measuring.md` says so, as in v3.
8. **No verdict, and no right, made up, small or not there, until all are judged.** Until then: `40 of 152 answers are judged`. Facts are there at once.
9. **`[answers]` in the manifest:** `without_a_source = "say_so"` or `"own_knowledge"`. The first is the default: whatever the model adds counts. With the second, questions without an answer don't count for `made_up`, for a RAG that is meant to answer from what the model knows. The table then says so.

## Notes
10. The judge's agreement: `the judge gave the same label twice for 15 of 16`. Under 90% it starts with `careful:` and says that the verdicts on the answers may not hold.
11. What the judge is worth: one line with the numbers of 10 and the model they are for.
12. How many labels are the user's.
13. `right` and `made_up` both have a verdict and point in different directions: that Lyra doesn't say which counts more.
14. Questions without an answer that were answered `right` in a row: their number and names, since the set may be wrong there.
15. With a saved result: since when its labels are, and that another judge may have given them.
16. A saved result without answers: right and made up are shown without a verdict.

## Leaving with 1
17. With `against`: facts count as documents do: a question that had them and no longer does is lost, and more than `--allow-lost` of them is a 1. In `lyra answers` (08), where labels are there, `right` or `made_up` with the verdict `worse` is a 1 too.

**May touch:** `src/lyra/measure.py`, `src/lyra/answers.py`, `src/lyra/judging.py`, `src/lyra/results.py`, `src/lyra/manifest.py`, `tests/unit/`, `tests/integration/test_measure_toy.py`, `tests/integration/test_answers_kept.py`, `tests/toy.py`, `tests/fixtures/toy_rag/`

**Must not touch:** `src/lyra/stats.py`, `src/lyra/engine.py`, `src/lyra/server.py`, `src/lyra/cli.py`
