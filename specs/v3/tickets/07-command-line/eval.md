# 07 Eval

- **Claude-runs:** on the toy project, the installed `lyra compare toy query --with wide` prints the expected text (seconds replaced), exit 0.
- **Claude-runs:** `--save before`, a change to the toy's source that loses one question, `--against before`: exit 1 and the question's text in the output; with `--allow-lost 1`, exit 0.
- **Claude-runs:** a pipeline that has only scores, made clearly worse for ten questions: `--against` exits 1; unchanged, 0.
- **Claude-runs:** one question of twelve that ends in an error: exit 1, and the text says which.
- **Claude-runs:** each way to exit 2: no question set, an unknown variant, an unknown saved result, a taken name, the same name saved and compared against, two pipelines and none named. Each text says what to do next, and no process was started.
- **Claude-runs:** `--json` parses, holds the same numbers as the table, and stdout has nothing else, with a target that prints on import.
- **Claude-runs:** Ctrl+C during the second variant: exit 130 within the time the other commands take, and no process is left.
- **Claude-runs:** the table of the PRD's example is at most 80 columns wide; queries with emoji, half surrogate pairs and terminal control codes are printed safely, also into a pipe with code page 1252.
- **Claude-runs:** the median of ten cold `lyra --help` isn't more than 50 ms above that of 0.2.0.

Done when all pass on Windows and Linux.
