# 03 Eval

Tests start the real script as a process and talk to it over its pipes; nothing is mocked.

- **Claude-runs:** `uv run pytest tests/unit/test_worker.py`, all four stage kinds of the toy RAG answered by one process.
- **Claude-runs:** a target that prints with `print`, with `sys.__stdout__`, with `os.write(1, ...)` and from a child process during a call: every reply line still parses.
- **Claude-runs:** a target whose call runs a child process that reads stdin finishes, and the next request is answered.
- **Claude-runs:** closing the worker's stdin during a 30 s call ends the process within 2 s.
- **Claude-runs:** in one process, in this order: an import error, a constructor error, a bad argument, an exception in the call, a datetime in the result, `sys.exit(3)` in the target, then a good call that succeeds. A counter file shows the retriever was built once (D2, D4).
- **Claude-runs:** the `bind` error for a removed parameter names it and lists the ones accepted (D9).
- **Claude-runs:** a target repo with its own `shape.py`, `main.py` and `resolve.py` imports its own.
- **Claude-runs:** `frameworks` tests: a LangChain `InMemoryVectorStore` retriever (`invoke`), the same store's `similarity_search_with_score`, and a LlamaIndex retriever each return canonical documents through a manifest-style stage with no hook.
- **Claude-runs:** `worker_compat` tests pass on Python 3.9.

Edge cases: an async target called twice reuses one loop; a 5 MB result; non-ASCII text both ways on Windows; a target that changes the working directory; a module that fails to import the first time and works the second.

Done when CI is green, `worker-compat` and `frameworks` jobs included.
