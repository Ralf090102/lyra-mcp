# 13 Eval

- **Claude-runs:** steps 1 to 6, each with its command and numbers in `evidence/real-run.md`. The commit with the settings is older than the first answer.
- **Claude-runs:** the search for questions, quotes, passages and answers in the evidence finds nothing, and finds one that is put in on purpose.
- **Claude-runs:** Orion's repo and data, and the user's `~/.lyra`, are the same as before, by hash.
- **Claude-runs:** asking takes at most 40 minutes, the stop included.
- **Claude-runs:** the bug sweep's findings are fixed, each with a test that failed before, or are in the backlog with the user's word.
- **User-checks:** the user reads ten answers on the page, drawn at random from those that decided, and says with which labels they disagree. Without a model's help: it is the only human look at Orion's labels.
- **User-checks:** the user asks Claude, in a session of their own, whether some change gives better answers, and says whether the reply helped.

Done when every Claude-runs item passes, and the first user-check is answered.
