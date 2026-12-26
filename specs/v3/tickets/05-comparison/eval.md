# 05 Eval

- **Claude-runs, worked by hand:** a fake engine with five questions, two steps and two variants. Every field of every row equals the values written out in the test's table, `found_after` and the losing step included.
- **Claude-runs, second opinion:** on 200 generated results, `found`, `silent`, `rank` and `found_after` equal those of a separate 20-line function in the test that works on plain lists.
- **Claude-runs:** a variant equal to the baseline: nothing won or lost, p = 1, `can't tell` everywhere.
- **Claude-runs:** the naive trap from the spike: a variant that returns everything wins on `found` and loses on `silent`, and the comparison says both. The same set without unanswerable questions gives the note about them.
- **Claude-runs, verdicts:** three wins and no loss is `can't tell`, and the note says 3 changed and 6 are needed; six wins is `better`. With two more variants that change nothing, six wins has p = 0.094 and is `can't tell`; the same when those two failed at once.
- **Claude-runs, errors:** a variant that fails at once doesn't stop the others. A baseline with errors at 10 of 20 questions that a variant answers: the variant isn't `better`, and the note counts 10 pairs left out. A baseline that fails at the first question raises the target's own error.
- **Claude-runs:** a mistake in the last variant's `args` raises before a process is started.
- **Claude-runs, time:** with a limit that ends in the second variant, the first one's row is complete and the second is in `unfinished`. With one that ends in the baseline, the error has the three numbers and names `stop_project`.
- **Claude-runs:** an exception from `progress` at question 3 comes out of `measure`, and the project can be used again at once.
- **Claude-runs:** scores of `None` for a third of a variant's questions: the mean has its count beside it, and the pairs are those that both sides have.
- **Claude-runs, end to end:** over the real worker with the toy project, 12 questions and four variants (`args`, two of `pipeline`, one of them the pipeline that ends in generate and evaluate, and `env`) give the rows that a script calling the toy's functions directly gives. `found` for the pipeline with generate is that of its reranker.

Done when all pass, and the end-to-end run takes under 20 s.
