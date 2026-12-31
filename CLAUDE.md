# Lyra

An MCP server and a command line that run the stages of any RAG from one config file per project. `README.md` is for users, `docs/design.md` has the modules, the worker's protocol and the decisions, `specs/` the plan, the tickets and the board.

## Commands

```
uv run ruff check . && uv run ruff format --check .
uv run mypy && uv run mypy --platform linux
uv run pytest -q                                # about 8 minutes; starts real processes
uv run python scripts/smoke_wheel.py            # builds the wheel and starts the installed server
uv run --group frameworks pytest -q -m frameworks
LYRA_COMPAT_PYTHON="$(uv python find --no-project 3.9)" uv run pytest -q -m worker_compat
```

Edit nothing in this repo while the tests run. The toy RAG lies in it, and a comparison starts anew when a file of its RAG's repo changes, so a test that goes on with one fails.

To try something by hand, set `LYRA_HOME` to a temporary folder first. `~/.lyra` holds the user's own projects.

## Rules

- `src/lyra/worker/` runs inside other projects' interpreters: standard library only, Python 3.9 syntax, no import from Lyra.
- No engine call on the main thread or on an event loop's thread, or Ctrl+C lands inside a connector.
- `str(error)` of a `LyraError` is the whole text for the user.
- Nothing in a tool call may choose a program, path, address, header or hook.
- The tests of behaviour use real processes and the toy RAG in `tests/fixtures/toy_rag` (`tests/toy.py` makes a home for it). No fixed sleeps: wait for a file or an event, with a limit.
- Windows and Linux both count, and so do both kinds of virtual environment on Windows: uv's, and Python's own, whose `python.exe` starts the real interpreter as a child.
- The repo is public: no machine paths, names or addresses in it.

## Tests on real projects

`uv run pytest -m live` runs Orion and WiQAS as they are on the owner's machine, and never runs in CI.

- **Orion:** either account may run `tests/integration/test_live_orion.py`. It works on a copy of Orion's data, and its last test sees that nothing of the user's has changed. Never point anything else at Orion's own data folder.
- **WiQAS:** `tests/integration/test_live_wiqas.py`, and the tickets marked `owner` in `specs/board.md`, belong to the owner's account. Other sessions leave them alone.
