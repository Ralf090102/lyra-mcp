# 02 Question sets

`src/lyra/questions.py`: reads, checks and extends a project's questions, and says whether a text holds a quote. It knows neither the engine nor the server.

## The file
`<home>/questions/<project>.toml`:
```toml
schema = 1

[[questions]]
query = "What does a Van pattern on a cat look like?"
expect = ["All-white body with colored markings on the head and tail only"]

[[questions]]
query = "What is the capital of Mongolia?"
expect = []                       # nothing in the data answers it

[[questions]]
query = "Do cats purr?"
expect = ["Cats purr when they are happy"]
reference = "Yes, when they are happy."   # for pipelines that score answers
```
- `query`: text, not blank. `expect`: a list of quotes; **one** of them is enough. `expect` must be there even when it is empty, so that a forgotten quote isn't read as "no answer".
- `reference`: optional text.
- An unknown key, a blank query, a quote with fewer than 8 letters and digits, and two questions with the same query (rule 1) are problems. All of them are reported at once, each with the question's number and the start of its query, as `ManifestError` does for manifests.

## Interface
```python
class Question: query: str; expect: tuple[str, ...]; reference: str | None
    .key -> str                      # 12 hex digits of a hash of all three; saved results use it in place of the text
    .answerable -> bool              # `expect` isn't empty
    .right(content: str) -> bool
class QuestionError(LyraError): problems: list[str]
def questions_path(home: Path, project: str) -> Path
def read_questions(path: Path) -> list[Question]          # no file: an empty list
def add_questions(path: Path, new: list[Question]) -> int  # the number in the file afterwards
```

## Rules
1. **Comparing texts:** NFKC, case-folded, NFKC again, then only what `str.isalnum` accepts is kept. So white space, hyphens at line ends, Markdown and kinds of quotation marks never matter. A document is right when a quote, treated this way, is part of its content, treated the same way. Two queries are the same if only capitals, white space and the signs that end them (`.`, `?`, `!`) differ; every other sign counts.
2. **Adding** writes new `[[questions]]` blocks at the end and leaves every byte before them as it was, comments included. The whole new file is read and checked before it replaces the old one; if anything is wrong, nothing is written. The replacement is a rename in the same folder, with the retry on Windows that `lock.py` has.
3. A file with a mistake is never extended.
4. Control characters and half surrogate pairs in new texts are refused by name.
5. A file may start with a byte order mark and may have Windows line ends; new blocks use the file's own line ends.
6. Two threads that add at once both get their questions in. Between two processes the last one wins, as with the lock.

## Non-goals
- Questions that need several passages. Two questions about one passage aren't refused, but the docs advise against them (09).
- Judging a quote. One that is too common, or a number that is part of another, makes wrong documents right; the docs say how to choose one (09).
- Lists of document ids. Weights, tags, several sets per project.

**May touch:** `src/lyra/questions.py`, `src/lyra/lock.py` (only to share its patient rename), `tests/unit/test_questions.py`

**Must not touch:** `src/lyra/engine.py`, `src/lyra/manifest.py`, `src/lyra/server.py`, `src/lyra/cli.py`
