# 11 Eval

- **Claude-runs:** the outside check of 5: 108 of 108 for both prompts. With one source line left out of the message it fails, and also with one left out of `given` only, which was the experiment's mistake.
- **Claude-runs:** the oracle on all 108 questions, for the cutoffs -3, -5 and -8: the same. With `k` changed on one side: exit 1.
- **Claude-runs:** the live tests of Orion pass. Without Ollama those that need it skip and say why.
- **Claude-runs:** before and after all of it, the names, sizes, times and hashes of the files in Orion's data folder are the same, `git status` of Orion is empty, and so are the files of `~/.lyra`.
- **Claude-runs:** `lyra check` on the example with its placeholders filled in: every stage ok, and `given` shown.

Done when all pass.
