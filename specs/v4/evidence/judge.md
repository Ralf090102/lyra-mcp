# How good the judge is

Two runs of ticket 10, both on 2026-12-31 with `claude-opus-5-6`, each in seven new sessions that had `next_answers` and `judge_answers` and nothing else. The answers and the people's labels are RAGTruth's (additions) and EVOUNA's (right), at the commits that `scripts/judge_check.py` names. The bars are from `bad7877`, before the build began. No answer of the experiment is in either run, and none of the first run is in the second.

| | Bar | Run 1, rules of `aa2bfb6` | Run 2, rules of `a45ff68` |
|---|---|---|---|
| any addition, of 30 that people marked | at least 24 | 28 (79-98%) | 29 (83-99%) |
| any addition, of 30 that people left unmarked | at most 11 | 10 (19-51%) | **12 (25-58%)** |
| serious, of 30 that people left unmarked | at most 5 | **8 (14-44%)** | 5 (7-34%) |
| planted wrong numbers called serious, of 30 | at least 24 | 30 (89-100%) | 30 (89-100%) |
| right or not as the person said, of 60 | at least 54 | 55 (82-96%) | 54 (80-95%) |
| the trap, of 2 | at least 2 | 2 | 2 |

In brackets: the 95% interval. In bold: the bar is missed. **Each run missed one, so the build stopped after the second.** The user accepted the judge as measured the same day, with this table and the readings below. The bar that the second run missed is about any addition; a verdict of `compare` uses the serious ones only. Lyra's note on how far to trust the judge has the second run's numbers.

Without a bar:

| | Run 1 | Run 2 |
|---|---|---|
| serious, of 30 marked | 24 (63-90%) | 19 (46-78%) |
| marked as evident: any addition, serious | 22 and 19 of 24 | 24 and 15 of 25 |
| marked as subtle: any addition, serious | 6 and 5 of 6 | 5 and 4 of 5 |
| second judge, marked: any addition, serious | 29 and 26 of 30 | 29 and 20 of 30 |
| second judge, unmarked: any addition, serious | 11 and 9 of 30 | 12 and 5 of 30 |
| the two judges agree: any addition, serious | 56 and 57 of 60 | 60 and 57 of 60 |
| the same label for an answer asked twice | 20 of 22 | 21 of 22 |
| the person said right: right, wrong, not there | 27, 3, 0 | 28, 2, 0 |
| the person said wrong: right, wrong, not there | 2, 25, 3 | 4, 22, 4 |

## What changed between the runs
The rules, once, as the ticket allows: what the question itself says is no addition, and a conclusion or a benefit that goes only a little further than `given` isn't serious. Fewer unmarked answers were called serious in the second run (5 instead of 8), but also fewer marked ones (19 instead of 24). With 30 other answers each time, both differences could be chance.

## The false alarms
Read one by one by the session that builds v4. It is the same model as the judge, so this is no outside check.

- **Run 1, the 8 called serious:** 5 say something that the text doesn't support or contradicts, 1 is a word of the question, 2 are mild conclusions.
- **Run 2, the 12 with any addition:** 10 say something that isn't in the text, contradicts it, or joins two statements that the text keeps apart. All 5 that were called serious are among them. The other 2 are mild conclusions, and neither was called serious.
