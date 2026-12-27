# 08 The MCP tools `compare` and `add_questions`

**First, a spike:** how long Claude Code waits for a tool, and whether progress messages change that. Measured with a tool that sleeps, on the installed version. The default of `limit_s` follows from it and is written down here.

**The spike, 2026-12-27**, Claude Code 2.1.356 on macOS, `claude -p` with a stdio server whose tool sleeps:

| Call | Settings | What happened |
|---|---|---|
| 1,900 s without a message | defaults | ended by Claude Code: "sent no response or progress for 1800s; aborting" |
| 1,900 s with progress each minute | defaults | the result arrived |
| 35 s without a message | no more than 10 s of silence allowed | ended after 30 s, since it looks every 30 s |
| 35 s with progress every 3 s | the same | the result arrived |
| 35 s with progress every 3 s | `MCP_TOOL_TIMEOUT` of 10 s | ended after 10 s: progress doesn't extend this one |
| 25 s | moved to the background after 5 s | Claude got a note at once and could go on |

- It asks for progress in every call, and it sends the server a cancellation when it gives up.
- Its documentation adds: the limit for a whole call is about 28 hours unless somebody sets one, and in an interactive session a call moves to the background after two minutes.
- **`limit_s` is 1500** (25 minutes). With a progress message after each question Claude Code never gives up. A client that doesn't show progress, or one very slow question, still leaves five minutes for the question that is running.

## `compare(project, pipeline=None, variants=[], args={}, save=None, against=None, limit_s=1500)`
1. `variants` are names from the manifest. `args` are variants made up for this call, arguments only: `{"wide": {"retrieve": {"k": 20}}}`. A name in both, or `baseline`, `before` or `now`, is an `InputError`.
2. **Nothing in the call can set an environment variable, a pipeline outside the manifest or a path.** `save` and `against` are names, checked as in 06. `save` never replaces a result: the error for a taken name says that the user can, with `lyra compare --save … --replace`.
3. The result has the rows, and per variant the verdicts, won, lost and notes. Queries are cut to 100 characters, and lists hold at most 10, with the number of the rest. The whole stays under 8,000 characters for 100 questions and four variants: when it doesn't, all lists are shortened evenly. Fields that have nothing to say are left out.
4. Progress messages after each question, when the client asked for them.
5. A client that cancels ends the comparison after the question that is running (an exception from `measure`'s `progress`).
6. Annotated as `run_stage` is: not read-only, since it runs the target.
7. Its description says: one question is an anecdote, so run this before calling a setting better; put every variant you consider into one call, since calling again and again finds a "better" by chance; report the verdict as it is, `can't tell` included.

## `add_questions(project, questions)`
1. `questions` is a list of `{query, expect, reference}`. It returns the number in the set now.
2. The project must exist. All of the questions are added or none. Existing ones can't be changed or removed over MCP.
3. The description says: take the quote from the source document and not from a result of Lyra's, since a set made of what the RAG finds can't show what it misses; at most one question per passage; ask as the user would, not in the passage's words; add questions that the data can't answer, with an empty `expect`; only what the user asked to add.
4. Annotated as writing, not destructive, not idempotent.

## Elsewhere
- `list_projects` shows `questions: 80 (20 without an answer)` and the names of the variants. A set that can't be read is a warning there and doesn't make the project unusable.
- The server's instructions name `compare` in one sentence.
- Without a question set, the error of `compare` says how to add one.

**May touch:** `src/lyra/server.py`, `src/lyra/mcp_models.py`, `tests/unit/test_server.py`, `tests/integration/test_stdio.py`, `scripts/smoke_wheel.py`

**Must not touch:** `src/lyra/engine.py`, `src/lyra/measure.py`, `src/lyra/cli.py`, `src/lyra/questions.py`
