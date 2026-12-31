# The docs, read by somebody new, 2026-12-31

Two new Claude sessions (Opus 5.6) got the README, `docs/`, `examples/`, Lyra 0.4.0 from the wheel, and a small RAG that nobody had wrapped: 28 sections of an invented handbook, a local model, and a class that searches by itself, puts a line with the page above each section, and answers with an apology when something fails. The task: wrap it, write ten questions, and say whether its `strict` prompt gives better answers than its `friendly` one. No other help.

| | First session | Second, with the docs corrected |
|---|---|---|
| Time | 5 minutes | 6 minutes |
| Wrapped, with what the model was given | yes, 3 of 3 texts | yes, 3 of 3 texts |
| `lyra check` | not possible, see below | passed the first time |
| right, `friendly` and `strict` | 7 and 0 of 8: `worse`, p = 0.016 | 3 and 0 of 8: `can't tell`, p = 0.25 |
| made up | 3 and 0 of 10: `can't tell`, p = 0.25 | 7 and 0 of 10: `better`, p = 0.016 |
| Judged by | itself, which it said | three new agents |

Both wrote their own questions, so the numbers differ. Both said the same, and it is true: `strict` isn't better as it is, since the model then answers with the name of a page only. Neither claimed more than the verdicts, and both named what the search misses. The RAG's files were the same afterwards.

## Where they got stuck, and what changed
| Session | Where | Now |
|---|---|---|
| 1 | `unknown key` for `output.given`: the `lyra` on its path was an older one (a mistake in this test's setup) | The README says which version it describes and how to update, and Troubleshooting has the message. Trying that out showed that an update on Windows breaks Lyra while a server runs, so the README says to close Claude Code first |
| 1 | `lyra init` didn't find a search that is called `lookup` | The guide says what the draft goes by, and to write the stage by hand. Drafting a hook is in the backlog |
| 1 | How to split a generator that searches by itself | An example in the guide |
| 1 | An error that leaves no trace in the answer | The guide says where to catch it |
| 1 | Python writes `__pycache__` into the RAG's folder | The guide names the variable, and other things that a RAG may write |
| 1 | How to choose ten questions | A paragraph in the guide on measuring |
| 1 | What a judge that knows the settings is worth | The same guide says why new agents should judge |
| 2 | Three snippets, and only the example of Orion puts them together | The guide says so where the third one is |
| 2 | Where a print in a hook goes | The guide says to write to a file |
| 2 | The first line of a questions file isn't in the README | It is |
| 2 | Whether the fact `7` is found in `17` | No, and the guide says so |
| 2 | 22 answers to judge, and not 20 | The README says why there are more |
| 2 | An honest "I don't know" to a question with an answer counts nowhere | The guide says so. A column for it is in the backlog |
| 2 | Cases that the rules for judges don't settle: an answer that is only the name of a page, one that contradicts itself, a placeholder | In the backlog, since new rules have to be measured again |
