# 03 Eval

- **Claude-runs, stopped anywhere:** a process that writes a run of 40 answers is killed at 25 random moments, between writes and, by a cut file, inside one. Each time a second process goes on, and the run at the end equals one that was never stopped, line by line apart from times. No answer is asked for twice except the one that was running.
- **Claude-runs, the fingerprint:** changing one of these starts a new run: an argument, a variant's name, an environment value, a byte of the hooks, a commit, an uncommitted edit of a tracked file, a question, the number of answers. Changing one of these doesn't: a fact, the order of keys in the manifest, a comment in it.
- **Claude-runs:** asking the same of a complete run calls the target 0 times. With `fresh`, as often as the first time.
- **Claude-runs, clearing up:** three runs, one of them saved by name: after the third is complete, the saved one and the third are left. If the third stops halfway, all three are.
- **Claude-runs, results:** a file of 0.3.0 (a fixture written by it) loads. The installed 0.3.0 loads one of 0.4.0. A saved result whose run was deleted by hand: a note, and v3's numbers.
- **Claude-runs, broken files:** a cut last line; garbage in the middle; an empty `results.jsonl`; a missing `given.jsonl`; `schema` 2. Each as the ticket says, and never a traceback.
- **Claude-runs, two at once:** a second process on the same project gets the error within 2 s. After the first is killed, it can start at once, on both systems.
- **Claude-runs:** the value of an environment variable is in none of the files, searched as bytes.

Done when all pass, on both systems.
