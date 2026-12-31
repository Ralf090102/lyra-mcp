# 05 Eval

- **Claude-runs, blind:** a run with rows, steps and arguments that have unmistakable names: none of them, no rank, no score and no run id is in any batch, searched as text in what the judge gets. With a row `before` that has labels: its items are in the batches like all others, without a sign.
- **Claude-runs, generated runs** (1 to 4 rows, 1 to 5 answers per question, 0 to 200 questions, texts from 0 to 100,000 characters, Latin and Chinese, a third of the answers equal between rows): every item is in exactly one batch, or two if repeated; the two are never in the same batch; no batch has different answers of two rows to one question; the parts of a long text put together are the text; the same seed gives the same batches.
- **Claude-runs, repeats:** 9 items: none. 10: one. 151: 16. The agreement for labels made by hand is the one worked out by hand.
- **Claude-runs, words, a table with the expected results:** `$` in "It costs $40" and not in "It costs 40"; `a month` over a line break; `**40**` against `40`; another apostrophe or dash; `4` in `40`: not found; `cost` in `costs`: not found; `-3` against `3`: not found; words of the given text that the answer doesn't have: not found.
- **Claude-runs, labels:** each reason to refuse, alone and all in one call: nothing is written, and the error names every one. The same call sent twice: the second is accepted, changes nothing and says so. A label for a long item without the code of its last part: refused.
- **Claude-runs, order:** the judge's second label for an item doesn't count. One by the user does, a second one by the user too, and the judge's is still in the file. The user's label through the id of a repeat changes the item.
- **Claude-runs, stopped:** a process killed while it writes labels: after a restart the labels of each call are all there or none. Killed between the last answer and `batches.json`: the batches are made at the next call, the same as without the stop.
- **Claude-runs, two judges** that label different batches at the same time, in two processes: all labels are there.
- **Claude-runs, 16:** labels all alike, and none with an addition: the notes. One that differs: no note.

Whether the rules make a good judge is measured in 10.

Done when all pass, on both systems.
