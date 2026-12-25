# 02 Eval

- **Claude-runs:** `uv run pytest tests/unit/test_manifest.py tests/unit/test_shape.py tests/unit/test_models.py tests/unit/test_errors.py`.
- **Claude-runs:** one manifest with six different mistakes gives one `ManifestError` naming all six by key path. A missing step, a repeated step and an unknown kind are each refused at load (D6).
- **Claude-runs:** a folder with one good and one broken manifest loads both, the broken one as `BrokenManifest`.
- **Claude-runs:** the manifest model has no key that a run's `args` could reach to choose a program: `args = { python = "x" }` stays an ordinary argument (D8).
- **Claude-runs:** `detect` then `apply` gives the same canonical documents for: a list of dicts, a list of objects, `(results, timing)`, `{"results": [...]}`, an object with a typed `.results`, `[(doc, 0.5)]`, `[NodeWithScore-like]`, a list of strings, and Orion's HTTP body, which has no `id`.
- **Claude-runs, copied from the real targets:** Orion's `GenerationResult` gives an answer and its `sources`; WiQAS's generator dict gives an answer; WiQAS's `"An error occurred while processing your query: …"` in place of documents gives a `ShapeMismatch` that contains that text, both when detecting and with a fixed mapping of `.`; ragas's `EvaluationResult` gives the same scores as an object and as a dict.
- **Claude-runs:** `given = {"documents": "0"}` keeps that field and detects the others; `detect: false` with `score` unset gives null scores.
- **Claude-runs:** an object whose `text` is a method and whose `content` is a string gives the string.
- **Claude-runs:** `to_json_safe` on a datetime, a numpy float (skipped without numpy), NaN, a `Path`, a set, a self-referencing dict, `object()` twice (equal text), and an object whose `__repr__` raises: always JSON-dumpable, never an exception (D4).
- **Claude-runs:** `shape.py` loads by file path under Python 3.9 with nothing imported from `lyra` or outside the standard library.

Edge cases: an empty result list; two content fields that differ; `content` missing from the second document only; an integer id; `metadata = None`; Windows and POSIX venv layouts for the default `python`; a manifest saved with a UTF-8 BOM.

Done when these pass on both systems in CI.
