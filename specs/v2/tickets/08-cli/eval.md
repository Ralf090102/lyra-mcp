# 08 Eval

Tests run the installed `lyra` command as a process with a temporary `LYRA_HOME`.

- **Claude-runs:** `uv run pytest tests/unit/test_cli.py`.
- **Claude-runs:** on a copy of the toy RAG: `lyra init`, set the check query, `lyra check` exits 0 and writes a lock whose four stages are `checked`.
- **Claude-runs (D9):** then rename a parameter in the copy: `lyra check --signatures` exits 1 and names it, and a counter shows the function wasn't called.
- **Claude-runs:** `init` twice: the second refuses with exit code 2; `--force` keeps a `.bak`.
- **Claude-runs:** the placeholder query, an empty result, a broken manifest beside a good one (the good one is still checked, exit code 2), an unknown project name (lists the known ones).
- **Claude-runs:** with `PYTHONIOENCODING` unset and code page 437 on Windows, a check whose document holds `ñ` and `漢` prints and exits 0.
- **Claude-runs:** no worker process is left after any command, including one ended by Ctrl+C.

Done when CI is green on both systems.
