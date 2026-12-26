# 02 Eval

- **Claude-runs, comparing:** the quote "information about muscle length" is found in "in forma-\ntion about **muscle** length"; "café menu prices" in its decomposed form; a quote with straight quotation marks in a text with curly ones. "Return rate is 80%" isn't found in "Return rate is 18%".
- **Claude-runs, reading:** a file with five different mistakes gives five problems in one error, each naming its question. A missing `expect` is a problem, an empty one isn't. A missing file gives an empty list, a folder in its place an error.
- **Claude-runs, adding:** a file with comments, a byte order mark, Windows line ends and no newline at its end keeps its old bytes as a prefix of the new file, and the new questions read back equal. Generated texts (quotation marks, backslashes, newlines, emoji, `[[questions]]`, `#`) survive the round trip.
- **Claude-runs, adding:** a duplicate, a too short quote and a file that already has a mistake are each refused, and the file's bytes are the same as before.
- **Claude-runs:** 8 threads that add 5 questions each leave 40.
- **Claude-runs:** `.key` changes with the query, a quote or the reference, and is the same in a new process.

Done when all pass and each was seen failing on a broken variant.
