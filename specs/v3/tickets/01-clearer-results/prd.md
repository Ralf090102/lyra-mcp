# 01 Results that explain themselves

Three things that made Claude guess in the trial of 2026-12-26.

## Behaviour
1. **`args` in every result.** `run_stage`, and each step of `run_pipeline`, show the arguments used: the manifest's with the run's over them. Text longer than 200 characters is cut and marked with `…`. Left out when empty.
   In the trial, `k=5` gave two documents, and nothing in the result said that five had been asked for.
2. **`documents_in`:** how many documents a step was given. Left out for a step that takes none. "3 in, none out" names the reranker as the one that dropped them.
3. **`doc` in `describe_stage`:** the docstring of the function that `call` names, cut to 1,500 characters and marked when cut. For a class instance that is called, its `__call__`; without one, the field is left out. In the trial, Claude tried `search_type="keyword"`; the docstring says `'semantic' or 'hybrid'`.
   - `lyra check` puts it in the lock (an optional field, `schema` stays 1), so that `describe_stage` stays instant. A lock from before v3 has none, and `describe_stage` then leaves it out.
   - A changed docstring is not drift: `differences` ignores it, and so does `definition`.
   - A docstring that can't be read, or isn't text, counts as none.
4. **Errors without Lyra's own frames.** Frames of `src/lyra/worker/` and of Python's own import machinery (`importlib`, `<frozen importlib…>`) are dropped from the traceback of a failed call, wherever they are, and so are the lines under them. A hook's frames stay, since the user wrote them. When no frame is left, there is no traceback. The type and message stand in the first line only.
   - An exception with a cause keeps the cause, with its frames filtered in the same way.
   - The 2,000 characters are cut from the front, after the filtering.

## Example
```
ValueError during call: Unsupported search type: keyword. Use 'semantic' or 'hybrid'.
  File "D:/rag/src/retriever.py", line 337, in query
    results = self._perform_search(query_text, k=k, search_type=search_type)
  File "D:/rag/src/retriever.py", line 168, in _perform_search
    raise ValueError(f"Unsupported search type: {search_type}. Use 'semantic' or 'hybrid'.")
```

## Non-goals
- Reading allowed values out of the docstring.
- Changing `max_chars` or what is cut in documents.

**May touch:** `tests/unit/test_docs.py`, `src/lyra/worker/main.py`, `src/lyra/worker/resolve.py`, `src/lyra/models.py`, `src/lyra/lock.py`, `src/lyra/engine.py`, `src/lyra/mcp_models.py`, `src/lyra/server.py`, `src/lyra/errors.py`, `src/lyra/runtime/process.py`, `src/lyra/cli.py`, `tests/`, `README.md`

**Must not touch:** `src/lyra/manifest.py`, `src/lyra/scan.py`, `src/lyra/worker/shape.py`
