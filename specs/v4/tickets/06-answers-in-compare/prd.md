# 06 Answers in `compare`

`measure` keeps a run (03) if every row's pipeline has an answer step. If only some have one, it keeps none, and a note names the rows that lack it. The function that shows a run again from the disk is the same that shows a new one, so both say the same.

## Asking
1. `runs`, 1 to 10, is how often each question is asked in each row. The usual number is 1. More than one is an error if a row's pipeline has no answer step.
2. v3's measures (found, silent, documents, characters) come from the first answer's run through the pipeline. Scores of an `evaluate` stage are the mean over a question's answers. A question of which one answer ended in an error counts as failed, as in v3: the others alone could be the easier ones. The same command asks only that one again.
3. Answers are taken over (02) between rows, for the answer with the same number, and also after a stop, since the hash of the inputs is kept (03). Never from the row `before`, whose answers are of older code.
4. `limit_s` over, Ctrl+C, a cancelled call or a crash: the run stays. If time was over, `measure` returns what it has, marked as unfinished, with how much is asked and how much is left, even if the first row isn't done. For pipelines that keep nothing, all of this stays as in v3.
5. The first question's error under the project as it is still ends the comparison, but only if the run has no result of that row yet.
6. The word for a new run is `fresh`, in the command line, the tool and `measure`. What `measure` calls `fresh` today, starting the process anew, is called `restart`.
7. Notes: `went on with the run of 12:01: 80 of 324 answers were there`; `nothing was asked: …` (03, 5); and if a run that wasn't judged is left behind, which one and what differs (03, 6), unless nothing was answered in it.

## Measures

| Measure | Of which questions | Value of an answer | Verdict |
|---|---|---|---|
| `right` | with an answer | 1 if `right` | yes, more is better |
| `made_up` | all | 1 if at least one addition is serious | yes, less is better |
| `facts` | those with `facts` | 1 if it has them all (04) | no; a count |
| small additions | all | the number of answers with small ones only | no; a count |
| `not_there` | without an answer | 1 if `not_there` | no; a count |

8. **A question's value is the mean over its answers**, so that several answers never count as several questions. With one answer the table shows `61 of 84` and v3's interval, with more a percentage without an interval.
9. **Right and made up get verdicts as in v3:** the exact test on the differences by question, corrected for the number of variants. Not corrected for the number of measures; `docs/measuring.md` says so, as in v3.
10. **No verdict, and no right, made up, small or not there, until all are judged** (05, 9). Until then: `40 of 152 answers are judged`. Facts are there at once.
11. **`[answers]` in the manifest:** `without_a_source = "say_so"` or `"own_knowledge"`. The first is the default: whatever the model adds counts. With the second, questions without an answer don't count for `made_up`, for a RAG that is meant to answer from what the model knows. The table then says so.
12. **A saved result keeps, for each question, whether it had its facts, and a hash of those facts,** so that a machine without `answers/`, such as CI, can compare them. If the facts have changed since, the question isn't compared, unless the kept answer is there to check again. With several answers a question has its facts if at least half of them do.

## Notes
13. The judge's agreement: `the judge gave the same label twice for 15 of 16`. Under 90% it starts with `careful:` and says that the verdicts on the answers may not hold. Also 05, 16.
14. What the judge is worth: one line with the numbers of 10 and the model they are for.
15. How many labels are the user's.
16. `right` and `made_up` both have a verdict and point in different directions: that Lyra doesn't say which counts more.
17. Questions without an answer that were answered `right` in a row: their number and names, since the set may be wrong there.
18. A saved result without answers: right and made up are shown without a verdict.
19. The note of 01, 1, for a variant that changes nothing: for pipelines with an answer step only if all answers are the same too.

**May touch:** `src/lyra/measure.py`, `src/lyra/answers.py`, `src/lyra/judging.py`, `src/lyra/results.py`, `src/lyra/manifest.py`, `src/lyra/server.py` and `src/lyra/cli.py` (the new name `restart` only), `README.md` (the manifest's reference), `tests/unit/`, `tests/integration/test_measure_toy.py`, `tests/integration/test_answers_kept.py`, `tests/integration/test_compare_cli.py`, `tests/toy.py`, `tests/fixtures/toy_rag/`, `src/lyra/engine.py` (three small additions to `Trial`, see Amendments)

**Must not touch:** `src/lyra/stats.py`, the rest of `src/lyra/engine.py`, `src/lyra/questions.py`
