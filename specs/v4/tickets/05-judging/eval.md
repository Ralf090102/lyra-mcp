# 05 Eval

- **Claude-runs, blind:** a run with rows, steps and arguments that have unmistakable names: none of them, no rank, no score and no run id is in any batch, searched as text in what the judge gets.
- **Claude-runs, generated runs** (1 to 4 rows, 1 to 5 answers per question, 0 to 200 questions, texts from 0 to 200,000 characters): every item is in exactly one batch, or two if repeated; the two are never in the same batch; no batch has two rows' answers to one question; the parts of a long text put together are the text; the same seed gives the same batches.
- **Claude-runs, repeats:** 9 items: none. 10: one. 151: 16. The agreement for labels made by hand is the one worked out by hand.
- **Claude-runs, labels:** each reason to refuse, alone and all in one call: nothing is written, and the error names every one. Words with another apostrophe, a line break or Markdown between them are found. Words from the given text that aren't in the answer are refused.
- **Claude-runs, order:** a second label by the judge is refused. One by the user counts, a second one by the user too, and the judge's is still in the file.
- **Claude-runs, stopped:** a process killed while it writes labels: after a restart every label is there whole or not at all.
- **Claude-runs, two judges** that label different batches at the same time, in two processes: all labels are there.

Whether the rules make a good judge is measured in 10.

Done when all pass, on both systems.
