# 03 The generic worker

One script, run by the target's own interpreter, that serves any Python target through the wire format in 02.

## Behaviour
1. Started as `<target python> <path>/src/lyra/worker/main.py` with the target's root as working directory.
2. Before anything else it moves the protocol off the standard descriptors: private, non-inheritable copies of 0 and 1, then 0 is pointed at the null device and 1 at stderr. The `ready` line goes out on the copy. Whatever a target prints goes to stderr, and a child process a target starts can neither read a request nor hang on the pipe.
   Requests are read on their own thread. When stdin closes, the process ends at once with `os._exit(0)`, even during a call, so a worker never outlives Lyra.
3. The target's root is `sys.path[0]`. No Lyra folder stays on `sys.path`, and Lyra's helper modules are loaded by file path under names starting `_lyra_`, so a target's own `shape.py` or `main.py` is never shadowed.
4. **describe**: import the module, resolve the call, read `inspect.signature`, and return the parameters. `self`, `*args` and `**kwargs` aren't listed; `**kwargs` sets `accepts_extra`. Annotations and defaults are turned into text or JSON-safe values. Constructing an object (`Class()`) happens here too, since the bound method needs it. A callable without a readable signature, or a mapped parameter that is positional-only, is a `resolve` error that suggests a hook.
5. **call**: resolve; `signature.bind` with input + args before calling, and a mismatch is a `bind` error with the parameter list (D9); call; await a coroutine on the loop of the module that `call` names (11); run `shape.detect` with the request's `mapping` as `given` when `detect` is true; then `shape.apply`.
6. Objects built by `()` are kept per call-expression prefix, so `Retriever().query` and `Retriever().warm` share one `Retriever`.
7. **Every** exception while serving a request becomes an error reply with its phase, and the worker goes on serving. That includes import errors (D2), results that won't serialise (D4), `SystemExit` raised by a target, and a request line that isn't valid JSON (reply with `id: null`). `KeyboardInterrupt` ends the worker.
8. A `ShapeMismatch` becomes a `shape` error with its `shape` object.
9. A generator or async generator result is refused in the `shape` phase, with a message pointing to a hook.
10. An object whose construction failed isn't kept; the next request tries again.
11. **Event loops.** All modules share one loop, current while they are imported, built and called, and kept for the worker's lifetime. A module that sets a loop of its own, or an event loop policy of another kind, while it is imported gets that loop (a new one of that kind if it set none), and so does what is imported after it; earlier modules keep theirs. Setting a policy of the same kind again changes nothing. A coroutine for a loop that the target runs in a thread is handed to that thread. A closed loop is replaced before the next use.

## Decisions
- Standard library only, Python 3.9 or newer; an older interpreter gets one clear line on stderr and exit code 3.
- Logging: nothing of Lyra's own unless `LYRA_WORKER_DEBUG=1`, then to stderr.

## Known limits (for the README)
- A function defined in a hooks file can't be sent to a process pool where children are spawned (Windows, macOS); put it in a module of the target.
- Where the target's root holds a file named like a standard library module, such as `queue.py`, the library's wins.
- A stage that closes the loop it was given breaks the connections that earlier stages keep on it.
- Two modules can't share one async client if either of them, or a module imported between them, sets a loop of its own or a policy of another kind. A client built before the same module sets a policy of another kind is on the wrong loop, as it is without Lyra.
- A loop or a policy that a constructor or a function sets isn't used for that object's `async def` methods. Set it at the top of the module, or write a hook.
- A module that a function imports while it runs, and that is a stage of its own later, gets the loop of the time it became a stage. A policy set by such an import isn't seen as the choice of modules that rely on it later.
- A coroutine on a loop that the target runs in a thread hangs until the time limit if that loop stops meanwhile.
- On Python 3.13 and older on Linux, an async stage that starts subprocesses fails once another module or a function picks uvloop; on 3.10 and older, forked children share the worker's event loop.

## Non-goals
Process lifecycle and timeouts (06), parallel requests, reloading changed target code (stop the project instead).

**May touch:** `src/lyra/worker/main.py`, `resolve.py`, `tests/unit/test_worker.py`, `tests/unit/test_worker_frameworks.py`, `tests/fixtures/worker_targets/`

**Must not touch:** `src/lyra/worker/shape.py`, `src/lyra/models.py`, `src/lyra/manifest.py`, `pyproject.toml`
