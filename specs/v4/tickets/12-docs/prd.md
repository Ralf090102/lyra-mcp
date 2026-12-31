# 12 Docs and version

1. **`README.md`:** the section "Is it better?" goes on to answers: one comparison of the toy with its judging, all real output. The tools get the two new ones, the folder of files gets `answers/`. **Security:** what is in it (questions, answers, texts of the documents), that it stays on this machine, that the texts go to Claude when it judges, and how to delete it.
2. **`docs/measuring.md`:** a part on answers:
   - what right, made up, serious and small mean, with examples;
   - what the judge is worth (10), that agreement shows a steady judge and not a right one, and why a person should read the page;
   - one answer or several: more questions say more than more answers;
   - what `can't tell` means when right goes up and made up too;
   - prompts and settings of the model as variants, with an example;
   - `facts` for CI, which work without the folder `answers/`, and that `lyra compare` alone gives no verdict on answers;
   - known limits: the judge can guess a looser cutoff from longer texts; a changed index isn't noticed, so a comparison after a new ingestion takes `--fresh`, also in the part on `--against`; each measure has its own 5%.
3. **`docs/wrapping-a-rag.md`:** `output.given`, with a hook for a RAG that adds source lines or retrieves by itself, and how to check it against what is really sent.
4. **`docs/design.md`:** the new modules, the run on disk, the protocol's `given`, and the decisions of v4's plan that a reader of the code needs.
5. **`docs/toy-questions.toml`** gets `facts` for one question.
6. **`CHANGELOG.md`** and version 0.4.0, with what 0.3.0 can't read any more: a question set with `facts`, a manifest with `lower_is_better`, `given` or `[answers]`.
7. `CLAUDE.md`: the length of the test run, if it changed.

**May touch:** `README.md`, `docs/`, `CHANGELOG.md`, `CLAUDE.md`, `pyproject.toml`, `uv.lock`, `src/lyra/__init__.py`, `tests/unit/test_docs.py`

**Must not touch:** the rest of `src/`
