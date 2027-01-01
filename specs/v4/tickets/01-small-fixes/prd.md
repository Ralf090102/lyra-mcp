# 01 Small fixes from the trial

1. **A variant that changes nothing.** If a variant gave, for every question that both rows have, the same ranks, number of documents, characters and scores as the first row, its notes say: `it gave the same result as <first row> for all <n> questions. Its settings may be the project's own by now`. Not with `--against`, where the same result is the good news, and not for a pipeline with a `generate` step, where only the answers may differ (06 adds those). From five questions on, and only if none failed in just one of the rows.
2. **What p is corrected for.** The description of the MCP tool `compare` says: `p is already corrected for the number of variants in the call`.
3. **Lower is better.** An `evaluate` stage takes `lower_is_better = ["error_rate"]`, names of its scores. Verdicts, won and lost turn around; the mean is shown as it is. A name that no result has is a note, not an error. The table and the tool mark the score: `error_rate (lower is better)`.
4. **Yes/no scores.** `True` counts as 1 and `False` as 0 in what an evaluate stage returns, detected or mapped.
5. **The exit code hears scores.** With `--against`, a score with the verdict `worse` ends with 1 too when the pipeline has documents. So does a score that is gone for more questions than `--allow-lost` says. Before, only pipelines without documents looked at scores.

A saved result of 0.3.0 can be compared with as before.

**May touch:** `src/lyra/measure.py`, `src/lyra/cli.py`, `src/lyra/server.py`, `src/lyra/mcp_models.py`, `src/lyra/manifest.py`, `src/lyra/worker/shape.py`, `README.md` (the manifest's reference, which a test compares with the code), `tests/unit/`, `tests/integration/test_compare_cli.py`, `tests/integration/test_measure_toy.py`, `tests/fixtures/`

**Must not touch:** `src/lyra/engine.py`, `src/lyra/stats.py`, `src/lyra/questions.py`, `src/lyra/results.py`
