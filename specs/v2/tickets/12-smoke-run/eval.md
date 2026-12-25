# 12 Eval

- **Claude-runs, owner's account:** steps 1–4 and 7, each with its tool call and output in `specs/v2/evidence/smoke.md`.
- **Claude-runs, second account:** step 5, run as a delegate on that account; its `list_projects` output is pasted.
- **Claude-runs:** step 6 passes when `lyra check` exits 0 for that example, the manifest and hooks together are at most 60 lines, and the agent changed no file of Lyra's. Where it got stuck is written down whatever the outcome.
- **Claude-runs, owner's account:** `claude -p` with one question about Orion's documents and only Lyra's tools gives an answer that names the document it came from.
- **User-checks:** the user asks Claude one real question about a RAG through Lyra in a session of their own and says whether the answer was useful.

Done when every Claude-runs item passes. A failure of step 6 is a finding about the README or `init`, and it is fixed before the version closes.
