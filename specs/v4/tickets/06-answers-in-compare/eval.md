# 06 Eval

- **Claude-runs, by hand:** a run of 12 questions, 3 rows and labels written by hand, its table worked out on paper first: every number, verdict and p-value. Once with one answer per question, once with three.
- **Claude-runs, a setting that changes nothing:** 2,000 simulated comparisons of 108 questions, each with its own chance of a made-up and of a right answer, the same in both rows. The chances come from Beta(0.07, 0.11), which has 5 of 46 questions disagree with themselves over three answers, as in the experiment, and from Beta(0.3, 0.7), which is rougher. At most 5% give a verdict, for each measure, with one variant and with three, with one answer and with three.
- **Claude-runs, a setting that moves single questions but not the whole:** in 15 of 100 questions one of the rows, drawn by a coin, goes to a chance of 0.02 or 0.98. Three answers each, chances from Beta(0.3, 0.7). By question at most 5% give a verdict. With each answer entered as a question of its own about 9% do, so that this mistake fails the test.
- **Claude-runs, a real difference, one variant:** 9 questions won and 1 lost (p = 0.021) give `better` for right; 9 more made up and 1 fewer give `worse`. The same with three variants: `can't tell` (0.064).
- **Claude-runs, half judged:** no verdict and no share for the four, the number that is missing, and facts, found and scores as always. With all items judged and one repeat missing: the same.
- **Claude-runs, over real processes:** the toy with a generate stage that gives another answer each time and counts its calls. The process is killed at 5 random questions, once right after the first row; asked again, it goes on, and the table equals the one from the same answers without a stop. A variant that changes the documents of 3 of 12 questions: 12 + 3 calls in all, with the stop too.
- **Claude-runs, code that changes:** a compare in a server, an edit of the target's code, the same compare: the answers are the new code's.
- **Claude-runs, an index that changes:** a complete run against a saved result, another index, the same command: the line that nothing was asked stands above the table. With `--fresh` it is asked again.
- **Claude-runs, against a saved result:** saved, judged, then compared after a commit: the old answers aren't asked again, they are all judged again except those with a label of the user's, and a label that the user changes changes the table.
- **Claude-runs, facts without `answers/`:** saved, the folder deleted, a question that had its facts loses them: it is counted as lost.
- **Claude-runs, each note** of 7 and 13 to 19 appears when it should, and not in the run next to it. For 19: a variant that changes only the prompt.
- **Claude-runs, v3 unchanged:** pipelines without an answer step give the same output as 0.3.0, compared as text, and write nothing to `answers/`.
- **Claude-runs, `own_knowledge`:** the same labels with both settings, worked out by hand.
- **Claude-runs, edge cases:** no question with an answer; none without; one question; a row whose every answer failed; all answers empty.

Done when all pass, on both systems.
