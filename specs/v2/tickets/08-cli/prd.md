# 08 Command line: `lyra init`, `lyra check`, `lyra serve`

## Behaviour
- **`lyra init <repo> [--name N] [--python P] [--force]`** writes `<home>/projects/<name>.toml` from 05's draft. The name defaults to the folder's, in lower case with other characters as `-`. It prints each stage it chose with file and line, what needs a decision, and the next command. When the draft has no active stage, it says that the manifest needs a hook before `lyra check` can load it, and still exits 0. An existing manifest is never overwritten without `--force`, which keeps the old one as `<name>.toml.bak`, or as `.bak2`, `.bak3` and so on when there is a backup already: no backup is ever overwritten.
- **`lyra check [project ...] [--stage S] [--signatures]`** with no project checks all of them.
  - Every stage runs with `use_lock=False` and a live describe, so a stale or wrong lock can't get in the way.
  - Per stage: describe, then a live call with `[check]` values: retrieve first, its documents to rerank and generate, generate's answer to evaluate. With several retrieve or generate stages, the first in the file supplies the others, unless a pipeline names one before the stage being checked. With no earlier stage to supply an input, the value comes from `[check]`; with neither, the stage is `skipped` with the reason.
  - Per stage it prints the result, seconds, the mapping it found, and for documents the count and the first one's id, score and first 80 characters, so a person can see whether the right field was read.
  - The description and the run each say which `definition` they are of. If the two differ, the stage was edited in between: it fails and nothing is recorded, since one entry must not hold one version's parameters and another's result. After an edit during the call, what ran is recorded, and the entry is `stale`. Parameters aren't compared: a function may change its own mutable default.
  - A manifest removed during its check fails its stages; the other projects are still checked.
  - `--stage` with a name that no readable manifest has is unknown only if every chosen manifest can be read; otherwise the broken one is reported.
  - A stage that passes is written to the lock. A failed stage leaves its old lock entry alone.
  - A retrieve that returns no documents fails: "the check query found nothing; choose one your data answers".
  - The placeholder query from `init` (`lyra.scan.PLACEHOLDER_QUERY`) is refused.
  - `--signatures` compares signatures with the lock and calls nothing: a changed or missing parameter fails. A stage that was never checked is skipped, unless it can't be loaded; a lock that can't be read fails. This is the quick check to run after a target changes; it still imports the target and builds the object.
  - Workers are stopped at the end.
  - Exit codes: 0 all passed or skipped, 1 a stage failed, 2 a usage or manifest error.
- **`lyra serve`** calls `lyra.server.main(home)`. `lyra-mcp` stays as a second name for it, so existing registrations keep working.
- Ctrl+C (and Ctrl+Break on Windows) stops the workers and exits with code 130. On Windows a main thread that waits for a lock or queue doesn't see Ctrl+C, so the work runs on another thread while the main one waits in short steps.
- **`lyra --version`**, and `--home` on every command, which wins over `LYRA_HOME`.
- Errors print one readable block to stderr; a Python traceback of Lyra's own appears only with `--debug`. That includes the trace of an error in which no line is the target's, as after a typo in `call`.

## Decisions
- `argparse`, plain text output, no colour. UTF-8 is set on stdout and stderr, since a Windows console may use another code page.
- `--json` isn't in v2; the MCP tools are the machine interface.

**May touch:** `pyproject.toml`, `uv.lock`, `src/lyra/cli.py`, `tests/unit/test_cli.py`, and in `src/lyra/engine.py` only the field `definition` of `StageView`

**Must not touch:** `src/lyra/server.py`, the rest of `src/lyra/engine.py`, `src/lyra/scan.py`, `src/lyra/lock.py`
