# 04 Facts

An optional key of a question, for those who want answers checked without a judge, as in CI.

```toml
[[questions]]
query = "What does the premium plan cost?"
expect = ["the premium plan is 49 euros a month"]
facts = ["49", "month"]
```

1. **An answer has the facts** if it holds each of them. A fact is compared by its letters and digits, as a quote is, and must begin and end where a word or a number does: `5` isn't in `15` or `5.5`, `110000` is in `$110,000`, `49 euros` is in `49 Euros`.
2. A fact has at least one letter or digit. Given for a question with an empty `expect`, it is a mistake.
3. **Facts aren't part of the question's key**, so adding them doesn't detach a saved result. With kept answers they are checked anew each time, so facts that are added later count for old answers.
4. `add_questions` takes `facts`. As before, a question that is there can't be changed over MCP; the error says to edit the file.
5. Lyra 0.3.0 refuses a file with the key as unknown. The changelog says so.

**May touch:** `src/lyra/questions.py`, `src/lyra/server.py`, `src/lyra/mcp_models.py`, `tests/unit/test_questions.py`, `tests/unit/test_server.py`, `tests/unit/test_invariants.py`

**Must not touch:** `src/lyra/measure.py`, `src/lyra/answers.py`, `src/lyra/results.py`
