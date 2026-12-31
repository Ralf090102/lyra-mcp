# 01 Eval

Each of the five is first shown failing on 0.3.0.

- **Claude-runs:** the toy with a variant that repeats the manifest's own arguments: the note is there, in the terminal and in the tool. With one question that differs: no note. With `--against` and nothing changed: no note. A variant that changes only an argument of a generate step: no note.
- **Claude-runs:** a score `error_rate` that falls from 0.4 to 0.1 for ten questions: `better` with the key, `worse` without it, and the mean shown is 0.1 in both.
- **Claude-runs:** an evaluator that returns `{"correct": true}`, over the real worker on Python 3.9 and 3.12: a mean of 1.0. A mix of true, false and null: the null is no score.
- **Claude-runs, exit codes:** `retrieve > rerank > generate > evaluate` with the same documents and a clearly worse score: 1. The same with a score gone for one question: 1, and 0 with `--allow-lost 1`. Documents and scores the same: 0. The cases of v3 end as before.
- **Claude-runs, edge cases:** `lower_is_better` on a stage of another kind, an empty list, a name given twice: an error of the manifest that says which.

Done when all pass and v3's tests are unchanged, apart from texts that this ticket changes.
