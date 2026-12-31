# 08 Eval

- **Claude-runs, real processes:** compare, the line about the waiting answers, labels through 05's functions, `lyra answers`: the same table as `compare` shows when it is called again, which asks the target nothing.
- **Claude-runs:** Ctrl+C in a real console on Windows, and `SIGINT` on Linux, in the middle of an answer: exit 130 within 10 s, the one line, no process left, and the same command goes on. For a pipeline without answers v3's test passes unchanged.
- **Claude-runs, exit codes:** each row of the table, by `compare` on a run that is complete and by `answers`, which agree every time. Also facts lost with and without `--allow-lost`, a run that was deleted by hand, `--runs 0`, `--runs 11`.
- **Claude-runs:** a terminal of 80 characters: no line of the table wraps with names of 20 characters.
- **Claude-runs:** the output in a pipe under cp1252 has no traceback.

Done when all pass, on both systems.
