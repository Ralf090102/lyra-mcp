# 03 The generic worker

One script, run by the target's own interpreter, that serves any Python target through the wire format in 02.

## Behaviour
1. Started as `<target python> <path>/src/lyra/worker/main.py` with the target's root as working directory.
2. Before anything else it copies the real stdout, points file descriptor 1 at stderr for good, and prints the `ready` line on the copy. Whatever a target prints at any time goes to stderr.
3. The target's root is `sys.path[0]`. No Lyra folder stays on `sys.path`, and Lyra's helper modules are loaded by file path under names starting `_lyra_`, so a target's own `shape.py` or `main.py` is never shadowed.
4. **describe**: import the module, resolve the call, read `inspect.signature`, and return the parameters. `self`, `*args` and `**kwargs` aren't listed; `**kwargs` sets `accepts_extra`. Annotations and defaults are turned into text or JSON-safe values. Constructing an object (`Class()`) happens here too, since the bound method needs it.
5. **call**: resolve; `signature.bind` with input + args before calling, and a mismatch is a `bind` error with the parameter list (D9); call; await a coroutine on one event loop kept for the worker's lifetime; shape the result through `shape.apply`, detecting when no mapping is given.
6. Objects built by `()` are kept per call-expression prefix, so `Retriever().query` and `Retriever().warm` share one `Retriever`.
7. **Every** exception while serving a request becomes an error reply with its phase, and the worker goes on serving. That includes import errors (D2), results that won't serialise (D4), `SystemExit` raised by a target, and a request line that isn't valid JSON (reply with `id: null`). `KeyboardInterrupt` ends the worker.
8. stdin closing ends the worker with exit code 0.
9. A generator or async generator result is refused in the `shape` phase, with a message pointing to a hook.
10. An object whose construction failed isn't kept; the next request tries again.

## Decisions
- Standard library only, Python 3.9 or newer; an older interpreter gets one clear line on stderr and exit code 3.
- Logging: nothing of Lyra's own unless `LYRA_WORKER_DEBUG=1`, then to stderr.

## Non-goals
Process lifecycle and timeouts (06), parallel requests, reloading changed target code (stop the project instead).

**May touch:** `src/lyra/worker/main.py`, `resolve.py`, `tests/unit/test_worker.py`, `tests/unit/test_worker_frameworks.py`, `tests/fixtures/worker_targets/`

**Must not touch:** `src/lyra/worker/shape.py`, `src/lyra/models.py`, `src/lyra/manifest.py`, `pyproject.toml`
