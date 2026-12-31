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
    default: Any = None          # JSON-safe
    bound_to: str | None         # the canonical input mapped onto it

class StageDescription(BaseModel):
    params: list[Param]          # empty for an HTTP stage
    accepts_extra: bool          # the function has **kwargs, or the stage is HTTP

class Mapping(BaseModel):        # paths, see "Result shapes"; None = not set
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
    mapping: Mapping             # the mapping that was used, complete
    seconds: float               # from sending the request to its reply; waiting for a busy worker is not in it
    waited: float = 0.0          # time spent waiting for a busy worker
    cold: bool
    warnings: list[str] = []
```

**Cold** has one meaning everywhere: a stage is cold in a worker process until a *call* of that stage has succeeded in that process. Describing doesn't end it. For HTTP, "worker process" is the connector's lifetime. A cold call runs under `cold_timeout_s`, a warm one under `timeout_s`; a describe always runs under `cold_timeout_s`.

## Stage kinds

| Kind | Canonical inputs (`*` = required) | Must return |
|---|---|---|
| retrieve | `query`* | `documents` |
| rerank | `query`*, `documents`* | `documents` |
| generate | `query`*, `documents` | `answer`; `documents` too when the target returns its sources |
| evaluate | `query`, `answer`*, `reference`, `documents` | `scores` |

`documents` reaches a target as a list of dicts with exactly the keys `id`, `content`, `score`, `metadata`. An optional input a manifest doesn't map can't be given to that stage: passing it is an `InputError`, never a silent drop.

## Manifest (`lyra.manifest`)
```toml
schema = 1
name   = "orion"                    # ^[a-z0-9][a-z0-9_-]*$, equal to the file name
root   = "C:/path/to/Orion"          # absolute; the worker's working directory
python = "C:/path/to/Orion/.venv/Scripts/python.exe"  # optional; default: the venv in root/.venv
hooks  = "orion_hooks.py"           # optional; beside the manifest
idle_timeout_s = 900                # optional; 0 = never stop an idle worker
env = { TOKENIZERS_PARALLELISM = "false" }           # optional

[stages.retrieve]
kind  = "retrieve"
call  = "src.retrieval.retriever:OrionRetriever().query"
input = { query = "query_text" }    # canonical name -> the target's parameter
args  = { k = 5, enable_reranking = false }
timeout_s = 60                      # optional, default 60
cold_timeout_s = 300                # optional, default 300
output = { documents = "0" }        # optional; each field given here wins, the rest is detected

[stages.search_api]
kind  = "retrieve"
url   = "http://127.0.0.1:8000/api/query"   # POST, JSON body = input + args
input = { query = "query" }
headers = { Authorization = "Bearer ${ORION_TOKEN}" }  # optional; ${VAR} from the environment

[pipelines.query]
steps = ["retrieve", "rerank"]

[check]                             # what `lyra check` sends
query = "What is Drylab 3.0 and when will it launch?"
reference = "..."                   # optional
answer = "..."                      # optional
documents = ["text one", "text two"]  # optional; for a project that has no retrieve stage
```

`load_manifest(path) -> Manifest` raises `ManifestError` listing **every** problem, each as `<file>: <key path>: <what is wrong>`. `load_all(home) -> list[Manifest | BrokenManifest]` reads `projects/*.toml` in name order; a broken file yields a `BrokenManifest(name, path, problems)` and never stops the others. `lyra_home()` is `LYRA_HOME` or `~/.lyra`.

Checked at load (D6), with no target code run:
- unknown keys anywhere; unknown kind; exactly one of `call` / `url`; a `url` that isn't an http(s) address or holds a user name or password (they belong in `headers`); `headers` only with `url`; `python`, `root` and `hooks` needed only when a stage has `call`
- `root`, `hooks` and `python` exist
- `call` matches the grammar below; `hooks:` calls need `hooks`
- every required canonical input of the kind is mapped; no canonical name outside the kind; no two mapped to one parameter; no `args` key equal to a mapped parameter
- a pipeline's steps exist, are not repeated, and the list isn't empty; a step after a retrieve or rerank step that could take `documents` but doesn't map it is a **note** in `Manifest.notes`, since the target then ignores the retrieved documents
- a `${VAR}` that isn't set is not a load error; the HTTP connector reports it at call time

`pipeline_inputs(manifest, name) -> (required, optional)` names what the caller gives: mapped canonical inputs that no earlier step supplies. In a pipeline only retrieve and rerank steps supply `documents`, and only generate supplies `answer`.

**Call grammar:** `module.path:part.part...`, each part an identifier, optionally followed by `()`. `()` calls with no arguments. The last part has no `()`; the error suggests removing it. Module names are identifiers joined by dots; code in a folder that can't be imported by name needs a hook. The module `hooks` means the manifest's hooks file.

## Result shapes (`lyra.worker.shape`, standard library only, Python 3.9+)
Runs both in Lyra (HTTP) and inside targets (03), so it imports nothing from Lyra. Mappings here are plain dicts with the keys of `Mapping`.

- **Path:** `.` is the value itself. Otherwise segments joined by dots: an integer indexes a list or tuple, any other segment is a dict key, else an attribute. `0.page_content`, `node.text`, `results`.
- **`detect(kind, result, given=None) -> (mapping, warnings)`** fills what `given` leaves out.
  - *documents*: search the value itself, then dict values, tuple items and public non-callable attributes in order, two levels deep, for the first list whose first item has a content field. If none qualifies, the first list of plain strings, then the first empty list. Those two count at the top, in a tuple, or under a telling name (`documents`, `results`, `hits`, `contexts`, `sources` and similar), so a list of tags isn't taken for documents. With `content` given, the first list whose first item has text at that path. Item forms: a dict, an object with attributes, `(item, number)`, an object with `node` and `score`, and a plain string, which is its own content (`.`, or `0` in a pair).
  - *content*: first present of `content`, `page_content`, `text`, `chunk`, `body` whose value is a string. *id*: `id`, `document_id`, `doc_id`, `id_`, `node_id`, `chunk_id`. *score*: `score`, `similarity`, `relevance_score`, `rerank_score`. *metadata*: `metadata`, `meta`, `extra_info`. Callable values never count. For rerank, `rerank_score` and `relevance_score` come before `score`. A score without a number gives way to one that has it. What the first document lacks is taken from the first later one that has it.
  - *answer*: the value itself if it is a string, else the first of `answer`, `response`, `output`, `result`, `text`, `content` that is a string.
  - *scores*: its `scores` when that holds at least one number, else the value itself when it does.
  - generate: a missing `documents` isn't an error; the field stays unset.
  - Two candidates for one field with different values: the first wins, and a warning names both.
  - An empty document list: `documents` is set, item fields stay unset, and a warning says the shape is unproven.
  - Nothing found for a field the kind must return: `ShapeMismatch` whose message holds the value's type and its first 500 characters, so a target that answers with an error text shows that text.
- **`apply(kind, result, mapping) -> (data, warnings)`** gives JSON-safe data in canonical names.
  - `documents` must be a list or tuple, `content` a string, `answer` a string: otherwise `ShapeMismatch`, with the value's type and first 500 characters. It names the item's index when one item differs.
  - `id`: text of the value; derived as `sha256(content)[:16]` when unset, absent or null. `score`: a number, else null. `metadata`: a dict, else `{}`. When a path is set and some items lack it, one warning says how many.
  - `scores` keeps numbers and nulls from a dict or an object's public attributes, and drops everything else, booleans included.
- **`ShapeMismatch(message, field=None, path=None, found=())`** is this module's own exception; `found` lists the names that were there.
- **`to_json_safe(value)`** (D4): numbers with `.item()` become plain numbers, NaN and infinities null, dates ISO text, paths text, sets and tuples lists, pydantic models and dataclasses dicts, anything else its `repr` without memory addresses, cut at 200 characters. Depth is capped at 8. It never raises.

## Wire format (Lyra ↔ worker)
One JSON object per line, UTF-8, on the worker's original stdin and stdout.
```
<- {"ready": true, "python": "3.12.6", "pid": 4711}          once, at start
-> {"id": 7, "op": "describe", "stage": {STAGE}}
-> {"id": 8, "op": "call", "stage": {STAGE}, "input": {canonical: value}, "args": {...}, "mapping": {...}, "detect": true}
<- {"id": 7, "ok": true, "data": {StageDescription}}
<- {"id": 8, "ok": true, "data": {"documents"|"answer"|"scores": ..., "mapping": {...}, "warnings": []}}
<- {"id": 8, "ok": false, "error": {"phase": P, "type": "TypeError", "message": "...", "traceback": "...", "params": [...], "shape": {"field", "path", "found"}}}
```
- `STAGE` is `{"kind", "call", "input", "hooks": absolute path | null}`. `args` is already merged.
- `detect: true` passes `mapping` to `detect` as `given`; `detect: false` uses it as it is, so an unset field means the target has none.
- `P` is one of `import` (the module failed), `resolve` (a name isn't there, isn't callable, has no readable signature, or a mapped parameter is positional-only), `construct`, `bind`, `call`, `shape`. `params` comes with `bind`, `shape` with `shape`. `traceback` is the last 2,000 characters.

## Connector interface (`lyra.runtime.connector`)
```python
class Connector(Protocol):
    def describe(self, stage: Stage) -> StageDescription: ...
    def call(self, stage: Stage, input: dict[str, Any], args: dict[str, Any], mapping: Mapping, detect: bool) -> StageOutput: ...
    def state(self) -> Literal["stopped", "running", "busy"]: ...   # HTTP is always "running"
    def worker_id(self) -> int | None: ...   # changes whenever a new worker process starts; HTTP: constant
    def stop(self) -> bool: ...   # for good: waiting and later calls get a WorkerError; whether something was running; never raises

ConnectorFactory = Callable[[Manifest], Connector]
```
This ticket ships `lyra.runtime.process.PythonConnector(manifest)` and `lyra.runtime.http.HttpConnector(manifest)` as typed stubs whose methods raise `NotImplementedError`, so 07 can import them. 04 and 06 fill them in.

## Errors (`lyra.errors`)
`LyraError` and, under it: `ManifestError(problems)`, `NotFoundError(what, name, known)`, `InputError(message)`, `ContractError(message, params)` (arguments don't fit the function), `StageFailed(phase, type, message, detail)` (the target raised, or an HTTP error status), `ShapeError(message, field=None, path=None, found=())`, `StageTimeout(waited_s, ran_s, worker_ended=True)` (`worker_ended=False` for an HTTP service, which goes on by itself), `WorkerError(message, stderr_tail)` (didn't start, or died). `str(error)` holds the whole story a caller needs, `detail` or `stderr_tail` included. 04 and 06 turn a `ShapeMismatch` or its wire form into `ShapeError`.

## Fixed entry points
`lyra.server.main(home: Path | None = None) -> None` (09) and `lyra.cli.main(argv: list[str] | None = None) -> int` (08). The scripts are `lyra = "lyra.cli:main"` and `lyra-mcp = "lyra.server:main"`.

## Fixture
`tests/toy.py` with `make_home(tmp_path) -> Path`: writes a Lyra home whose `toy` project points at `tests/fixtures/toy_rag/` with the real absolute root and `sys.executable`. The toy RAG is stdlib only: a retriever class, a reranker, a generator whose constructor needs a config (so it needs a hook), an evaluator that needs a `reference`, and a counter file that records each construction and call. Every later ticket tests against it.

## Decisions
- `Document` keeps four fields. A target's extra fields are dropped; a reranker that needs one gets a hook.
- Types in `Param` inform and aren't enforced; the target judges its own values.

**May touch:** `src/lyra/models.py`, `manifest.py`, `errors.py`, `src/lyra/worker/__init__.py`, `shape.py`, `src/lyra/runtime/__init__.py`, `connector.py`, `process.py`, `http.py`, `tests/toy.py`, `tests/unit/test_manifest.py`, `test_shape.py`, `test_errors.py`, `tests/fixtures/toy_rag/`

**Must not touch:** `src/lyra/core/`, `src/lyra/adapters/`, `src/lyra/pipelines/`, `src/lyra/server.py`, `pyproject.toml`
