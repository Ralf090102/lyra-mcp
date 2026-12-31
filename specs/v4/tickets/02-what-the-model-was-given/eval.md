# 02 Eval

- **Claude-runs:** the toy gets a generate stage that puts `[From: <title>]` before each passage and returns that as `given`. Over the real worker, also on Python 3.9, and over HTTP: Lyra has exactly these texts, line breaks and umlauts included.
- **Claude-runs:** the same stage without the mapping, with `documents` in its input: given are the documents' contents. With neither: the note, and the numbers of v3.
- **Claude-runs, shapes:** a text; a list of texts; an empty list; a list with a number in it; a dict; `None`. The first three work, the others are a `shape` error that names `output.given`.
- **Claude-runs, taking over:** the toy counts its calls. A variant that changes only the reranker, and changes the documents of 3 of 12 questions: 12 + 3 calls. One that changes an argument of the generate stage: 12 + 12. One with its own environment: 12 + 12. A document with the same text and another score: called again.
- **Claude-runs:** for the taken-over answers, the evaluate step after it still runs, and `seconds` of the row is the median of the others.
- **Claude-runs, locks:** one written by 0.3.0 (a fixture) still says `checked` for each of its stages, and doesn't once `output.given` is added.
- **Claude-runs, edge cases:** `output.given` on a stage of another kind is an error of the manifest. A `given` of 2 MB arrives whole.

Done when all pass, on both systems.
