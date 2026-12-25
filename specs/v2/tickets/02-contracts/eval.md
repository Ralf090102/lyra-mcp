# 02 Eval

- **Claude-runs:** `uv run pytest tests/unit/test_manifest.py tests/unit/test_shape.py tests/unit/test_models.py tests/unit/test_errors.py`.
- **Claude-runs:** one manifest with six different mistakes gives one `ManifestError` naming all six by key path. A wire to a missing step, a repeated step and an unknown kind are each refused at load (D6).
- **Claude-runs:** a folder with one good and one broken manifest loads both, the broken one as `BrokenManifest`.
- **Claude-runs:** a manifest key that would choose a program per call doesn't exist: `args = { python = "x" }` is passed to the target as an ordinary argument and never reaches the launcher (D8).
- **Claude-runs:** `detect` then `apply` gives the same canonical documents for: a list of dicts, a list of objects, `(results, timing)`, `{"results": [...]}`, `[(doc, 0.5)]`, `[NodeWithScore-like]`, and Orion's HTTP body, which has no `id`.
- **Claude-runs:** `to_json_safe` on a datetime, a numpy float (skipped without numpy), NaN, a `Path`, a set, a self-referencing dict and an object whose `__repr__` raises: always JSON-dumpable, never an exception (D4).
- **Claude-runs:** `python3.9 -c` importing `shape.py` by file path works, with `sys.modules` holding nothing from `lyra` or outside the standard library.

Edge cases: an empty result list; two content fields that differ; a mapped path missing from the second document only (`ShapeError` names the index); Windows and POSIX venv layouts for the default `python`; a manifest saved with a UTF-8 BOM.

Done when these pass on both systems in CI.
