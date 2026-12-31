# 02 What the model was given

A judge can only say that an answer adds something if it sees what the model saw. The experiment's first page left out the source lines, and right citations would have counted as made up.

1. **`output.given`** for a `generate` stage: where in the result the text lies that the model was given. A text, or a list of texts, one for each passage. It is read only if the manifest names it; nothing is detected, since a wrong guess would make every label wrong. What isn't a text or a list of texts is a `shape` error. An empty list or an empty text means that the model was given nothing.
2. **What counts as given** for an answer: `output.given` if it is mapped, else the contents of the documents that Lyra passed into the stage, in order. The documents that a generate stage returns never count, as in v3.
3. **Whether answers can be judged** is known before a run: the answer step maps `output.given`, or its `input` maps `documents` and a document step comes before it. If not, `compare` still runs, no answer waits for a judge, and it has the note: `the answers of <pipeline> can't be judged, since nothing says what the model was given: map documents in the input of <stage>, or output.given`. `lyra check` shows the first 200 characters of `given` for a stage that has it.
4. **Taking an answer over.** `Trial.run` can be given the answers of earlier rows of the same comparison, never those of a saved result, since the code may have changed. It uses one, and doesn't call the stage, if all of this is the same: the stage, its arguments, the environment, and each input that the stage takes (for documents: ids, contents, scores and metadata, in order). The output says `reused`. A hash over all of this stands for it: a stage's output names it, and `Trial.run` takes a map from such hashes to outputs, so that it also works after a stop, when only the hash was kept (03). The steps after it run as usual. The row's time leaves that question out, as it does with a cold call.
5. **The protocol:** a reply to `call` may hold `given`, a list of texts. Without `output.given` nothing changes.
6. **Locks of 0.3.0 stay good:** `given` counts for a stage's `definition` in `lock.py` only where it is set.
7. `run_stage` and `run_pipeline` show `given` cut like a document, only if it is mapped.

**May touch:** `src/lyra/models.py`, `src/lyra/manifest.py`, `src/lyra/engine.py`, `src/lyra/worker/shape.py`, `src/lyra/worker/main.py`, `src/lyra/runtime/http.py`, `src/lyra/mcp_models.py`, `src/lyra/cli.py`, `src/lyra/lock.py`, `src/lyra/measure.py`, `README.md` (the manifest's reference), `tests/unit/`, `tests/integration/`, `tests/fixtures/`, `tests/toy.py`

**Must not touch:** `src/lyra/questions.py`, `src/lyra/results.py`, `src/lyra/stats.py`, `src/lyra/scan.py`
