# 10 How good the judge is

The rules (05) are new since the experiment, and Lyra tells its users what the judge is worth. So it is measured through Lyra's own tools, on answers that people labelled.

## Texts
1. **Additions:** RAGTruth (MIT licence), test part, question answering: 30 answers in which people marked words that the text doesn't support, and 30 without, drawn with a fixed seed, **none of them among the experiment's 60**.
2. **Right:** EVOUNA (Apache 2.0), questions of NaturalQuestions with a reference answer, a model's answer and a person's verdict: 30 right and 30 wrong ones, drawn with a fixed seed, among those not marked improper. The reference answer takes the place of the quote. Only `does` is measured here.
3. `scripts/judge_check.py` fetches both at a fixed commit, checks their hashes, and makes a project in a temporary `LYRA_HOME` whose generate stage returns the recorded answers. The texts don't enter this repo.

## Judging
4. A fresh agent with `next_answers` and `judge_answers` and nothing else, on the strongest model. It isn't told where the answers come from. A second one judges the same anew, so that two judges can be compared.
5. The script reads the labels and prints the table: caught and false alarms for any addition and for serious ones, agreement on right, each with its interval, and how often the two judges agree.

## What is good enough, set before the run
6. **Any addition:** at least 24 of 30 caught. **Serious ones:** at most 5 of 30 false alarms. **Right:** at least 54 of 60 as the person said.
7. If one is missed: the rules may be changed once, and the check is made again with 60 new answers of each kind. Both runs are in the evidence. If it is missed again, the build stops, and the user decides.

RAGTruth's people didn't tell serious from small, so how many serious ones are caught can't be judged by it. The number is shown as it is.

## Then
8. The numbers and the model's name go into the note of 06, 11.

**May touch:** `scripts/judge_check.py`, `specs/v4/evidence/judge.md`, `src/lyra/judging.py`, `src/lyra/measure.py`, `specs/v4/tickets/05-judging/prd.md`

**Must not touch:** the rest of `src/`
