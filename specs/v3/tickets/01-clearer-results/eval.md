# 01 Eval

- **Claude-runs:** over MCP with the toy project, `run_pipeline` with `args` for one step shows the merged arguments of both steps, and `documents_in` for `rerank` equals the number that `retrieve` returned. `retrieve` has no `documents_in`.
- **Claude-runs:** `describe_stage` on a function with a docstring shows it before `lyra check` (live) and after (from the lock, without starting a worker). With a lock written by 0.2.0, it answers without `doc` and without an error.
- **Claude-runs:** changing only the docstring leaves `lyra check --signatures` at `ok`, exit 0.
- **Claude-runs:** a toy function that raises two calls deep: the error has both of its frames, no path that contains `lyra/worker` in either slash, and its message once. The same for a hook, for `raise … from …`, for an error in a constructor and for one at import, which has no frame of `importlib`.
- **Claude-runs, edge cases:** a docstring of 5,000 characters, one that isn't text (`__doc__ = 3`), a property that raises when it is read; `args` holding a text of 10,000 characters.
- **Claude-runs:** the worker tests pass on Python 3.9.
- **Claude-runs:** a new test runs the README's tool examples on the toy project and compares the keys of each answer with the README's.

Done when all pass and each new test was seen failing first.
