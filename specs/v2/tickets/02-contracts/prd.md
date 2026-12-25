# 02 Contracts: manifest, models, errors, result shapes, wire format

Everything the later tickets share. Tickets 03–09 import from here and don't change it; if one needs a change, it stops and the coordinator decides.

## `lyra.models`
```python
StageKind = Literal["retrieve", "rerank", "generate", "evaluate"]

class Document(BaseModel):
    id: str
    content: str
    score: float | None = None
    metadata: dict[str, Any] = {}

class Param(BaseModel):          # one parameter of the target function
    name: str
    type: str | None             # the annotation as text; informative only
    required: bool
    default: Any = None          # JSON-safe, or its repr
    bound_to: str | None         # the canonical input mapped onto it

class StageDescription(BaseModel):
    params: list[Param]          # empty for an HTTP stage
    accepts_extra: bool          # the function has **kwargs, or the stage is HTTP

class Mapping(BaseModel):        # paths, see "Result shapes"
    documents: str | None = None
    id: str | None = None
    content: str | None = None
    score: str | None = None
    metadata: str | None = None
    answer: str | None = None
    scores: str | None = None

class StageOutput(BaseModel):    # what a connector returns for one call
    documents: list[Document] | None = None
    answer: str | None = None
    scores: dict[str, float | None] | None = None
    mapping: Mapping
    seconds: float               # time inside the target's function, model loading included
    cold: bool
    warnings: list[str] = []
```

## Stage kinds

| Kind | Canonical inputs (`*` = required) | Must return |
|---|---|---|
| retrieve | `query`* | `documents` |
| rerank | `query`*, `documents`* | `documents` |
| generate | `query`*, `documents` | `answer`; `documents` too when the target returns its sources |
| evaluate | `query`, `answer`*, `reference`, `documents` | `scores` |

`documents` reaches a target as a list of dicts with exactly the keys `id`, `content`, `score`, `metadata`.

## Manifest (`lyra.manifest`)
```toml
schema = 1
name   = "orion"                    # ^[a-z0-9][a-z0-9_-]*$, equal to the file name
root   = "D:/GitHub/Orion"          # absolute; the worker's working directory
python = "D:/GitHub/Orion/.venv/Scripts/python.exe"  # optional; default: the venv in root/.venv
hooks  = "orion_hooks.py"           # optional; beside the manifest
idle_timeout_s = 1800               # optional; 0 = never stop an idle worker
env = { TOKENIZERS_PARALLELISM = "false" }           # optional

[stages.retrieve]
kind  = "retrieve"
call  = "src.retrieval.retriever:OrionRetriever().query"
input = { query = "query_text" }    # canonical name -> the target's parameter
args  = { k = 5, enable_reranking = false }
timeout_s = 60                      # optional, default 60; a warm call
cold_timeout_s = 300                # optional, default 300; the first call in a worker
output = { documents = "0" }        # optional; overrides detection field by field

[stages.search_api]
kind  = "retrieve"
url   = "http://127.0.0.1:8000/api/query"   # POST, JSON body = input + args
input = { query = "query" }
headers = { Authorization = "Bearer ${ORION_TOKEN}" }  # optional; ${VAR} from the environment

[pipelines.query]
steps = ["retrieve", "rerank"]

[check]                             # what `lyra check` sends
query = "What is Drylab 3.0 and when will it launch?"
reference = "..."                   # optional, for evaluate
answer = "..."                      # optional, for evaluate when no generate stage exists
```

`load_manifest(path) -> Manifest` raises `ManifestError` listing **every** problem, each as `<file>: <key path>: <what is wrong>`. `load_all(home) -> list[Manifest | BrokenManifest]` reads `projects/*.toml` in name order; a broken file yields a `BrokenManifest(name, path, problems)` and never stops the others. `lyra_home()` is `LYRA_HOME` or `~/.lyra`.

Checked at load (D6), with no target code run:
- unknown keys anywhere; unknown kind; exactly one of `call` / `url`; `headers` only with `url`; `python`, `root` and `hooks` needed only when a stage has `call`
- `root` and `hooks` exist; `python` exists
- `call` matches the grammar below; `hooks:` calls need `hooks`
- every required canonical input of the kind is mapped; no canonical name outside the kind; no two mapped to one parameter; no `args` key equal to a mapped parameter
- a pipeline's steps exist, are not repeated, and the list isn't empty. `pipeline_inputs(manifest, name) -> (required, optional)` names what the caller must give: canonical inputs no earlier step returns
- a `${VAR}` that isn't set is **not** a load error; the HTTP connector reports it at call time

**Call grammar:** `module.path:part.part...`, each part an identifier, optionally followed by `()`. `()` calls with no arguments. The module `hooks` means the manifest's hooks file.

## Result shapes (`lyra.worker.shape`, standard library only, Python 3.9+)
Runs both in Lyra (HTTP) and inside targets (03), so it imports nothing from Lyra.

- **Path:** `.` is the value itself. Otherwise segments joined by dots: an integer indexes a list or tuple, any other segment is a dict key, else an attribute. `0.page_content`, `node.text`, `results`.
- `detect(kind, result) -> (mapping, warnings)`:
  - *documents*: the first list, searching the value itself, then dict values and tuple items in order, two levels deep, whose first item has a content field. Item forms: a dict, an object with attributes, `(item, number)`, and an object with `node` and `score`.
  - *content*: first present of `content`, `page_content`, `text`, `chunk`, `body`. *id*: `id`, `document_id`, `doc_id`, `id_`, `node_id`, `chunk_id`. *score*: `score`, `similarity`, `relevance_score`, `rerank_score`. *metadata*: `metadata`, `meta`, `extra_info`.
  - *answer*: the value itself if it is a string, else `answer`, `response`, `output`, `text`, `content`.
  - *scores*: the value itself if every dict value is a number or null, else `scores`; an object is read as its number-valued attributes.
  - Two candidates for one field with different values: the first wins, and a warning names both.
  - A document list with no items: `documents` is set, the item fields stay unset, and a warning says the shape is unproven.
- `apply(kind, result, mapping) -> dict` gives plain JSON-safe data in canonical names. A missing `id` becomes `sha256(content)[:16]`. A missing `score` is null. A path in the mapping that isn't there raises `ShapeError(field, path, found)`, where `found` lists the names that are.
- `to_json_safe(value)` (D4): numbers with `.item()` become plain numbers, NaN and infinities become null, dates become ISO text, paths become text, sets and tuples become lists, pydantic models and dataclasses become dicts, anything else its `repr` cut at 200 characters. Depth is capped at 8. It never raises.

## Wire format (Lyra ↔ worker)
One JSON object per line, UTF-8, on the worker's stdin and its original stdout.
```
<- {"ready": true, "python": "3.12.6"}                       once, at start
-> {"id": 7, "op": "describe", "stage": {STAGE}}
-> {"id": 8, "op": "call", "stage": {STAGE}, "input": {canonical: value}, "args": {...}, "mapping": {...} | null}
<- {"id": 7, "ok": true, "data": {StageDescription}}
<- {"id": 8, "ok": true, "data": {"documents"|"answer"|"scores": ..., "mapping": {...}, "seconds": 1.2, "warnings": []}}
<- {"id": 8, "ok": false, "error": {"phase": P, "type": "TypeError", "message": "...", "traceback": "...", "params": [...]}}
```
`STAGE` is `{"kind", "call", "input", "hooks": absolute path | null}`. `args` in a request is already merged. `mapping: null` means detect. `P` is one of `import`, `construct`, `bind`, `call`, `shape`. `params` is present for `bind` only. `traceback` is the last 2,000 characters. The `cold` flag is set by Lyra, not the worker.

## Connector interface (`lyra.runtime.connector`)
```python
class Connector(Protocol):
    def describe(self, stage: Stage) -> StageDescription: ...
    def call(self, stage: Stage, input: dict[str, Any], args: dict[str, Any], mapping: Mapping | None) -> StageOutput: ...
    def state(self) -> Literal["stopped", "running", "busy"]: ...   # HTTP is always "running"
    def stop(self) -> None: ...
```
`lyra.runtime.process.PythonConnector(manifest)` (06) and `lyra.runtime.http.HttpConnector(manifest)` (04) implement it. Both raise only the errors below.

## Errors (`lyra.errors`)
`LyraError` and, under it: `ManifestError(problems)`, `NotFoundError(what, name, known)`, `InputError`, `ContractError(message, params)` (arguments don't fit the function), `StageFailed(phase, type, message, detail)` (the target raised, or an HTTP error status), `ShapeError(field, path, found)`, `StageTimeout(waited_s, ran_s)`, `WorkerError(message, stderr_tail)` (didn't start, or died). `str(error)` always holds the whole story a caller needs, including `detail` or `stderr_tail`.

## Fixture
`tests/fixtures/toy_rag/`: a stdlib-only RAG with a retriever class, a reranker, a generator whose constructor needs a config (so it needs a hook), an evaluator, and its manifest and hooks file. Every later ticket tests against it.

## Decisions
- `Document` keeps four fields. A target's extra fields are dropped; a reranker that needs one gets a hook.
- Types in `Param` inform and aren't enforced; the target judges its own values.

**May touch:** `src/lyra/models.py`, `manifest.py`, `errors.py`, `src/lyra/worker/__init__.py`, `shape.py`, `src/lyra/runtime/__init__.py`, `connector.py`, `tests/unit/test_manifest.py`, `test_shape.py`, `test_models.py`, `test_errors.py`, `tests/fixtures/toy_rag/`

**Must not touch:** `src/lyra/core/`, `src/lyra/adapters/`, `src/lyra/pipelines/`, `src/lyra/server.py`, `pyproject.toml`
