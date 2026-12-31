# 09 Eval

- **Claude-runs, over stdio:** the toy, two variants, 12 questions: compare, every batch, labels for all, and the last call's comparison has the numbers and verdicts of `lyra answers --json`.
- **Claude-runs, blind:** in all that `next_answers` returned in that test there is no name of a variant, step, argument or run.
- **Claude-runs, safety:** labels for another project's items, an id of an older run, a batch that isn't there, words that aren't in the answer, 10,000 labels in one call: refused, and no file changed.
- **Claude-runs, overruling:** with an id from the page only: `next_answers` gives the item and its label, `judge_answers` changes it, and the table and the page follow.
- **Claude-runs, three judges at once,** each with its batch numbers, and one of them repeats a call: every item and repeat has one label, and the last call returns the comparison.
- **Claude-runs:** a batch of which half is labelled comes again with the other half.
- **Claude-runs:** `limit_s` of a few seconds with a slow toy: three calls with the same arguments finish the run, and no answer is asked for twice.
- **Claude-runs:** a client that cancels, and a server that is killed: the next call goes on.
- **Claude-runs, size:** 324 answers with five passages of 1,000 characters each: every result under the limit of 13, `compare`'s own under 8,000 characters. The same with Chinese texts, and with one of 100,000 characters.
- **Claude-runs, a new session:** `claude -p` with the toy and "Would k = 1 give worse answers than k = 3?": it compares, judges all, and its answer claims no more than the verdict. Whether it used a fresh agent for the judging is written down.
- **Claude-runs:** the wheel serves nine tools.

Done when all pass, on both systems, apart from the new session, which runs here.
