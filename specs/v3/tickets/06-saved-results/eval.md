# 06 Eval

- **Claude-runs, end to end:** save the toy project's result, change its source so that one question is lost, compare against the saved one: that question is under `lost`, and `now` was measured with the new code although a worker was running before.
- **Claude-runs, end to end:** change the source while a worker is running, then save: the saved ranks are those of the new code.
- **Claude-runs:** saving and comparing with nothing changed gives no won, no lost and equal ranks.
- **Claude-runs:** the bytes of a saved file contain none of the set's queries, quotes and references, no content or id of a toy document, and not the value of a variable set in `env`.
- **Claude-runs:** after one question is edited, one removed and one added, the note counts them, and the numbers come from the questions both sides have.
- **Claude-runs:** the toy's texts are cut into other pieces so that one quote is split: the question is under `lost`, and the note about chunking names it.
- **Claude-runs, errors:** an unknown name lists the known ones; a damaged file, one from a newer schema and one without a common question are each told apart, and no process was started; a name with `../` in it is refused; a taken name, a baseline with a failed question, and saving under the name compared against are refused, and the old file's bytes are the same.
- **Claude-runs:** a write that fails (the folder's place is taken by a file) still returns the comparison, with the error beside it.

Done when all pass on Windows and Linux.
