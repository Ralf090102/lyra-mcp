# 04 Eval

- **Claude-runs, a table of near misses:** at least 30 pairs of fact and answer, among them: `5` in `15`, `5.5`, `5th`, `5 %`; `110000` in `110,000`, `110.000`, `1,110,000`; `3.0` in `3.0`, `30`, `v3.0`; a name over a broken line, in Markdown bold, with another apostrophe; words in the other order; umlauts in both Unicode forms.
- **Claude-runs, generated input:** a fact put into random text between spaces or punctuation is always found; one with a letter or digit stuck to either end never is.
- **Claude-runs:** the key of a question is the same with and without facts, and equals the one that 0.3.0 computes.
- **Claude-runs:** facts with an empty `expect`, an empty fact, one of punctuation only, a number in place of a text: each an error that names the question, with all mistakes at once.
- **Claude-runs:** `add_questions` with facts writes a file that reads back the same. For a question that is there already: the error, and the file is unchanged.

Done when all pass.
