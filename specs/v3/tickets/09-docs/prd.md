# 09 Docs and version

## Behaviour
1. **`README.md`:** a section "Is it better?" after "The tools", with one question set, one comparison and what its verdict means, all from the toy project and all real output. The list of tools gets the two new ones, the folder of files gets `questions/` and `results/`. The first screen says in one line that Lyra compares settings.
2. **Its section on security:** "Lyra stores no documents and no questions" no longer holds. It says what is in a question set (queries and quotes), what is in a saved result (06), that a client can add questions and save results, and that it can't replace either.
3. **Its known limits:** each server and each `lyra compare` has processes of its own, so a big RAG can be loaded twice; `stop_project` first.
4. **`docs/measuring.md`,** for somebody who has a wrapped RAG and no questions yet, at most 140 lines:
   - where questions come from: passages drawn from the source files, and real questions that went wrong; why not from what the RAG returned;
   - at most one question per passage: two that are won together count as two wins and are one;
   - how to choose a quote: long enough to be in one passage only, no line-end hyphen, and no number that is part of another ("18%" is in "118%");
   - why questions without an answer, and about how many; near misses are worth more than nonsense;
   - how many questions: the table of `evidence/power.md`;
   - reading a comparison: found after each step, found against silent, `can't tell`;
   - what a verdict doesn't cover: many measures, many calls. Picking the best of many variants flatters it, so confirm the choice on questions that weren't used to choose;
   - measuring a change to the code or the index with `--save` and `--against`, what a split quote looks like after another chunking, and CI with the exit code;
   - a RAG that doesn't give the same result twice (a translation service, a language model): run the baseline against its own saved result first, and set `--allow-lost` by what that shows.
5. **`docs/design.md`:** the new modules, a trial, and the decisions of v3's plan that a reader of the code needs.
6. **`CLAUDE.md`:** the length of the test run, if it changed.
7. Version 0.3.0.

**May touch:** `README.md`, `docs/`, `CLAUDE.md`, `pyproject.toml`, `uv.lock`, `tests/unit/test_docs.py`

**Must not touch:** `src/`
