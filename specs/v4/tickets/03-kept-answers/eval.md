# 03 Eval

- **Claude-runs, stopped anywhere:** a process that writes a run of 40 answers is killed at 25 random moments, between writes and, by a cut file, inside one. Each time a second process goes on, and the run at the end equals one that was never stopped, line by line apart from times. No answer is asked for twice except the one that was running.
- **Claude-runs, the fingerprint:** changing one of these starts a new run, and the message names the part: an argument, a variant's name, an environment value, a header, a URL, `python`, a byte of the hooks, a commit, an uncommitted edit of a tracked file, a new file that isn't added yet, a question, the number of answers. Changing one of these doesn't: a fact, `[answers]`, the order of keys in the manifest, a comment in it, an ignored file.
- **Claude-runs:** asking the same of a complete run without failures starts no process. With `--fresh` it asks as often as the first time.
- **Claude-runs, A, then half of B, then A:** A is shown with its labels and isn't asked again.
- **Claude-runs, failures:** a question that fails twice and then works: one result, no error left. A row whose first question fails: the run is complete, and asking again asks all of that row.
- **Claude-runs, clearing up:** three runs, one of them saved by name: after the third is complete, the saved one and the third are left. If the third stops halfway, all three are. With a saved result that can't be read, all three are, and the note is there.
- **Claude-runs, results:** a file of 0.3.0 (a fixture written by it) loads. The installed 0.3.0 loads one of 0.4.0. A saved result whose run was deleted by hand: a note, and what it holds itself. One whose run id is `../x`: refused, nothing opened.
- **Claude-runs, broken files:** a cut last line; garbage in the middle; an empty `results.jsonl`; a missing `given.jsonl`; `schema` 2. Each as the ticket says, and never a traceback.
- **Claude-runs, two at once:** while one process asks, a second gets the error within 2 s. After the first has finished but still lives, and after it was killed, the second can start at once, on both systems.
- **Claude-runs:** the value of an environment variable and of a header is in none of the files, searched as bytes. On Linux the folder's mode is 0700.

Done when all pass, on both systems.
