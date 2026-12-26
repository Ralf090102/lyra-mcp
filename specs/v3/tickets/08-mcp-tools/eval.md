# 08 Eval

- **Claude-runs:** the spike's numbers are in the PRD, with the version of Claude Code.
- **Claude-runs, over stdio:** `add_questions` with 12 questions, `compare` with one variant of the manifest and one made up in the call: the rows equal those of `lyra compare --json` on a manifest that names both, seconds aside.
- **Claude-runs, safety:** a step of `args` that isn't in the pipeline (`env` and `pipeline` among them), an argument that `input` fills, a `save` of `../x`, a variant that the manifest doesn't have, and a name that is taken are each refused; no process was started, and no file was written or changed.
- **Claude-runs:** 100 questions of 300 characters, of which 40 change under each of four variants: at most 8,000 characters, and every variant still names questions and the number of the rest.
- **Claude-runs:** a client that cancels after the first question: the next call works as soon as the running question is done.
- **Claude-runs:** a client that asked for progress gets one message per question, in order; one that didn't gets none.
- **Claude-runs:** `list_projects` with a broken question set still lists the project's stages, with a warning that names the file.
- **Claude-runs:** the wheel serves seven tools.

Done when all pass on Windows and Linux.
