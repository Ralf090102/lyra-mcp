# 06 Eval

- **Claude-runs, by hand:** a run of 12 questions, 3 rows and labels written by hand, its table worked out on paper first: every number, verdict and p-value. Once with one answer per question, once with three.
- **Claude-runs, a setting that changes nothing:** 2,000 simulated comparisons, 108 questions, each with its own chance of a made-up and of a right answer, spread as in the experiment. For each measure at most 5% give a verdict, with one variant and with three, with one answer and with three. Entering each answer as a question of its own breaks this test.
- **Claude-runs, a real difference:** 9 questions won and 1 lost give `better` for right; 9 more made up and 1 fewer give `worse`.
- **Claude-runs, half judged:** no verdict and no share for the four, the number that is missing, and facts, found and scores as always.
- **Claude-runs, over real processes:** the toy with a generate stage that gives another answer each time. A comparison is killed at 5 random questions; asked again, it goes on, and the table equals the one from the same answers without a stop. A label that the user changes changes the table.
- **Claude-runs, against a saved result:** saved, judged, then compared after a commit: the old answers aren't asked again, their labels are there, and the note says from when.
- **Claude-runs, each note** of 10 to 16 appears when it should, and not in the run next to it.
- **Claude-runs, v3 unchanged:** pipelines without an answer step give the same output as 0.3.0, compared as text, and write nothing to `answers/`.
- **Claude-runs, `own_knowledge`:** the same labels with both settings, worked out by hand.
- **Claude-runs, edge cases:** no question with an answer; none without; one question; a row whose every answer failed; all answers empty.

Done when all pass, on both systems.
