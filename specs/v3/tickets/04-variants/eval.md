# 04 Eval

- **Claude-runs:** a manifest with six different mistakes in its variants gives six problems at once.
- **Claude-runs, with real processes:** a toy stage returns the value of an environment variable. The baseline gives the manifest's value, the variant its own, and a normal run afterwards the manifest's again.
- **Claude-runs, with real processes:** at every start of a worker the toy records which of its other workers are alive: none, ever, through a trial of baseline, variant with `env`, baseline; also when the manifest's `env` is edited in the middle. After the trial, after an error inside it, and after `engine.close()` in the middle, no process with a variant's environment is left.
- **Claude-runs:** while a trial is open, `run_stage` from another thread fails in under a second and its text names `stop_project`; `describe_stage` on a checked stage and a call for another project work. While a call is running, opening a trial fails in under a second, and the call gets its result.
- **Claude-runs:** `stop` during a run, and `stop` between two runs, each make the next `run` raise `TrialStopped`, and no process is started by it. A worker that is killed gives a failed run, and the next run works.
- **Claude-runs:** `plan` with an unknown argument on a checked stage raises without a process having been started.
- **Claude-runs:** after 30 trial runs, `documents_from` with a run id from before them still works.
- **Claude-runs:** with `fresh=True`, a changed source file of the toy takes effect; without it, it doesn't.
- **Claude-runs:** an edit of the manifest's `args` during a trial changes nothing in it and is used by the next call.

Done when all pass on Windows and Linux.
