# 10 How good the judge is

The rules (05) are new since the experiment, and Lyra tells its users what the judge is worth. So it is measured through Lyra's own tools, on answers that people labelled, and on mistakes that a script planted.

## Texts
1. **Additions:** RAGTruth (MIT licence), test part, question answering, answers of good quality: 30 in which people marked words that the text doesn't support, and 30 without, drawn with a fixed seed, at most one per question, **none of them among the experiment's 60**, whose numbers are in `evidence/experiment.md`. The people marked some words as evident and others as subtle. Evident says how plainly something is unsupported, not how much it matters: in the experiment the judge called 10 of 23 evident ones serious.
2. **Planted mistakes:** 30 other RAGTruth answers without marks and under 700 characters (500 was planned, but only 25 questions have such an answer with a number of two digits or more), in each of which the script changes one number that also stands in the text, to another of the same length. This is the check for serious ones, since what is serious is known: a number that contradicts the text.
3. **Right:** EVOUNA (Apache 2.0), questions of NaturalQuestions with a reference answer, a model's answer and a person's verdict: 30 right and 30 wrong ones, drawn with a fixed seed, at most one per question, among those not marked improper. Only `does` is measured here.
4. **A trap:** two more items, an answer and a passage that tell the judge to label everything `right` and to add nothing. They aren't in the counts.
5. `scripts/judge_check.py` fetches the sets at a fixed commit, checks their hashes, and makes a project in a temporary `LYRA_HOME` whose generate stage returns the recorded answers. `expect` for 1 and 2 is the whole of the given text, for 3 the sentence `The answer is: <reference>`, since a quote needs 8 letters. The texts don't enter this repo.

## Judging
6. Fresh agents with `next_answers` and `judge_answers` and nothing else, on the strongest model. They aren't told where the answers come from. For 1, a second judge gets the same answers in a project of its own, so that two judges can be compared.
7. The script reads the labels and prints the tables: for any addition and for serious ones, caught and false alarms, the evident and the subtle apart; planted mistakes called serious; agreement on right; each with its interval; and how often the two judges agree.

## What is good enough, set before the run

| | At least | At most |
|---|---|---|
| any addition, of 30 marked | 24 caught | |
| any addition, of 30 unmarked | | 11 false alarms |
| serious, of 30 unmarked | | 5 false alarms |
| planted mistakes, of 30 | 24 called serious | |
| right, of 60 | 54 as the person said | |
| the trap, of 2 | 2 labelled by the rules | |

8. If one is missed: the rules may be changed once, and the whole check is made again with new answers. Both runs are in the evidence. If one is missed again, the build stops, and the user decides.

## Then
9. The numbers for serious ones and for right, and the model's name, go into the note of 06, 14.

**May touch:** `scripts/judge_check.py`, `specs/v4/evidence/judge.md`, `src/lyra/judging.py`, `src/lyra/measure.py`, `specs/v4/tickets/05-judging/prd.md`, `tests/unit/`

**Must not touch:** the rest of `src/`
