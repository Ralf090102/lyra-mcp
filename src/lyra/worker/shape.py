"""Find and read canonical fields in whatever a RAG returns.

Runs inside targets as well as in Lyra, so: standard library only, Python 3.9 or newer, no import from Lyra.
A mapping is a plain dict from canonical field to path, or None where a field isn't set.
"""

from __future__ import annotations

import dataclasses
import datetime
import decimal
import enum
import hashlib
import math
import os
import re
import sys
import uuid
from collections.abc import Iterator
from typing import Any, Optional

FIELDS = ("documents", "id", "content", "score", "metadata", "answer", "scores", "given")
RETURNS = {"retrieve": "documents", "rerank": "documents", "generate": "answer", "evaluate": "scores"}

CONTENT = ("content", "page_content", "text", "chunk", "body")
ID = ("id", "document_id", "doc_id", "id_", "node_id", "chunk_id")
SCORE = ("score", "similarity", "relevance_score", "rerank_score")
# A reranker's documents often keep the retriever's `score` beside its own.
RERANK_SCORE = ("rerank_score", "relevance_score", "score", "similarity")
METADATA = ("metadata", "meta", "extra_info")
ANSWER = ("answer", "response", "output", "result", "text", "content")
# Names under which an empty list, or a list of plain strings, is taken for documents.
DOCUMENT_LISTS = frozenset(
    "documents docs results hits matches contexts context sources passages chunks nodes "
    "source_documents source_nodes".split()
)
EXCERPT = 500
MAX_DEPTH = 8
_MISSING: Any = object()


class ShapeMismatch(Exception):
    """The result doesn't hold what is needed. `found` lists the names that were there."""

    def __init__(self, message: str, field: Optional[str] = None, path: Optional[str] = None, found: Any = ()) -> None:
        super().__init__(message)
        self.field, self.path, self.found = field, path, list(found)


# --- reading values -------------------------------------------------------------------------------------------


def _is_position(name: str) -> bool:
    return name.isascii() and name.isdigit() and len(name) < 10


def _one(value: Any, name: str) -> Any:
    """One step into a value. Methods don't count, and a property that raises isn't there."""
    if isinstance(value, dict):
        return value.get(name, value.get(int(name), _MISSING) if _is_position(name) else _MISSING)
    if isinstance(value, (list, tuple)):
        return value[int(name)] if _is_position(name) and int(name) < len(value) else _MISSING
    try:
        found = getattr(value, name, _MISSING)
    except Exception:  # noqa: BLE001 - target code
        return _MISSING
    return _MISSING if callable(found) else found


def _get(value: Any, path: str) -> Any:
    if path != ".":
        for part in path.split("."):
            value = _one(value, part)
            if value is _MISSING:
                return _MISSING
    return value


def _names(value: Any) -> list[str]:
    """The names a value offers, for walking into it and for telling people what was there."""
    if isinstance(value, dict):
        return [str(key) for key in value]
    if isinstance(value, (list, tuple)):
        return [str(index) for index in range(min(len(value), 10))]
    if value is None or isinstance(value, (str, bytes, int, float)):
        return []
    names = [f.name for f in dataclasses.fields(value)] if dataclasses.is_dataclass(value) else []
    names += list(getattr(type(value), "model_fields", {}) or {})
    names += list(getattr(value, "__dict__", {}))
    slots = getattr(type(value), "__slots__", ())
    names += [slots] if isinstance(slots, str) else list(slots)
    return [name for name in dict.fromkeys(names) if not name.startswith("_") and _one(value, name) is not _MISSING]


def _excerpt(value: Any) -> str:
    text = _utf8(value) if isinstance(value, str) else repr(to_json_safe(value))
    return text[:EXCERPT] + ("..." if len(text) > EXCERPT else "")


def _join(base: str, name: str) -> str:
    return name if base == "." else base if name == "." else f"{base}.{name}"


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


# --- detecting ------------------------------------------------------------------------------------------------


def _pick(item: Any, names: tuple[str, ...], wanted: Any, warnings: list[str], field: str) -> Optional[str]:
    values = [(name, _plain_number(_one(item, name))) for name in names]
    present = [(name, value) for name, value in values if value is not _MISSING and isinstance(value, wanted)]
    if not present:
        return None
    (first, value), *others = present
    different = [name for name, other in others if other != value]
    if different:
        warnings.append(f"{field} is read from {first!r}; {', '.join(map(repr, different))} holds something else")
    return first


def _item_mapping(
    item: Any, warnings: list[str], kind: str = "retrieve", content: Optional[str] = None
) -> Optional[dict[str, Optional[str]]]:
    """Where the fields of one document sit, or None if the item isn't a document. `content` is a path to use."""
    if content is not None and not isinstance(_get(item, content), str):
        return None
    base, score = ".", None
    if isinstance(item, (tuple, list)):
        if len(item) != 2 or not _is_number(_plain_number(item[1])):
            return None if content is None else {"content": content, "id": None, "score": None, "metadata": None}
        base, score, item = "0", "1", item[0]
    elif _one(item, "node") is not _MISSING and _one(item, "score") is not _MISSING:
        base, score, item = "node", "score", _one(item, "node")
    if isinstance(item, str):
        return {"content": content or base, "id": None, "score": score, "metadata": None}
    if content is None:
        name = _pick(item, CONTENT, str, warnings, "content")
        if name is None:
            return None
        content = _join(base, name)
    found = {
        "id": _pick(item, ID, (str, int, uuid.UUID), warnings, "id"),
        "metadata": _pick(item, METADATA, dict, warnings, "metadata"),
    }
    mapping = {field: name if name is None else _join(base, name) for field, name in found.items()}
    if score is None:
        names = RERANK_SCORE if kind == "rerank" else SCORE
        name = _pick(item, names, (int, float), warnings, "score")
        if name is None:  # a later item may have a number there
            name = next((name for name in names if _one(item, name) is not _MISSING), None)
        score = name if name is None else _join(base, name)
    return {**mapping, "content": content, "score": score}


def _items_mapping(
    items: Any, warnings: list[str], kind: str, content: Optional[str]
) -> Optional[dict[str, Optional[str]]]:
    """That of the first item, with what it lacks taken from the first one that has it."""
    mapping = _item_mapping(items[0], warnings, kind, content)
    if mapping is None:
        return None
    for item in items[1:]:
        unset = [field for field, path in mapping.items() if path is None]
        if not unset:
            break
        other = _item_mapping(item, [], kind, content) or {}
        mapping.update({field: other.get(field) for field in unset})
    return mapping


def _plain_number(value: Any) -> Any:
    """A numpy or torch scalar, or a database's decimal, as a number."""
    if isinstance(value, decimal.Decimal):
        return math.nan if value.is_nan() else float(value)
    if isinstance(value, dict):
        return value
    try:
        item = getattr(value, "item", None)
        return item() if callable(item) else value
    except Exception:  # noqa: BLE001 - an array of several values, or target code
        return value


def _lists(result: Any) -> Iterator[tuple[str, list[Any]]]:
    """Every list in the result, the shallowest first, two levels deep."""
    level = [(".", result)]
    for depth in range(3):
        below: list[tuple[str, Any]] = []
        for path, value in level:
            if isinstance(value, list):
                yield path, value
            elif depth < 2:
                below += [(_join(path, name), _one(value, name)) for name in _names(value) if "." not in name]
        level = below


def _find_documents(
    result: Any, warnings: list[str], kind: str, content: Optional[str]
) -> Optional[dict[str, Optional[str]]]:
    strings = empty = None
    for path, items in _lists(result):
        name = path.rpartition(".")[2]
        telling = path == "." or _is_position(name) or name in DOCUMENT_LISTS
        if not items:
            empty = empty or (path if telling else None)
        elif isinstance(items[0], str) and content in (None, "."):
            strings = strings or (path if telling else None)
        else:
            seen: list[str] = []
            mapping = _items_mapping(items, seen, kind, content)
            if mapping:
                warnings += seen
                return {"documents": path, **mapping}
    if strings:
        return {"documents": strings, "content": "."}
    if empty:
        warnings.append("the document list is empty, so its shape is unproven")
        return {"documents": empty}
    return None


def _numbers(value: Any) -> dict[str, Any]:
    """The number, yes/no and null fields of a dict or object. Yes is 1, no is 0."""
    if isinstance(value, (list, tuple, str)) or value is None:
        return {}
    fields = {name: _plain_number(_one(value, name)) for name in _names(value)}
    fields = {name: int(number) if isinstance(number, bool) else number for name, number in fields.items()}
    return {name: number for name, number in fields.items() if number is None or _is_number(number)}


def _has_scores(value: Any) -> bool:
    """Not if it has nothing but flags, and numbers a level below: then `ok` stands beside the scores."""
    present = [name for name, number in _numbers(value).items() if number is not None]
    if any(not isinstance(_plain_number(_one(value, name)), bool) for name in present):
        return True
    return bool(present) and not any(_numbers(_one(value, name)) for name in _names(value) if name not in present)


def detect(
    kind: str, result: Any, told: Optional[dict[str, Optional[str]]] = None
) -> tuple[dict[str, Optional[str]], list[str]]:
    """The mapping for a result: what the manifest tells, and the rest found by looking. But not `given`: with the
    wrong text there, right answers would be judged as made up."""
    mapping: dict[str, Optional[str]] = {field: (told or {}).get(field) for field in FIELDS}
    warnings: list[str] = []
    if kind == "generate" and mapping["answer"] is None:
        if isinstance(result, str):
            mapping["answer"] = "."
        else:
            mapping["answer"] = next((name for name in ANSWER if isinstance(_one(result, name), str)), None)
    if kind == "evaluate" and mapping["scores"] is None:
        inner = _one(result, "scores")
        mapping["scores"] = "scores" if _has_scores(inner) else "." if _has_scores(result) else None
    if kind != "evaluate":
        found: Optional[dict[str, Optional[str]]] = None
        if mapping["documents"] is None:
            found = _find_documents(result, warnings, kind, mapping["content"])
            if found is None and mapping["content"]:  # for an error that names the fields there are
                found = _find_documents(result, warnings, kind, None)
        else:
            items = _get(result, mapping["documents"])
            if isinstance(items, (list, tuple)) and items:
                found = _items_mapping(items, warnings, kind, mapping["content"])
            elif isinstance(items, (list, tuple)):
                warnings.append("the document list is empty, so its shape is unproven")
        for field, path in (found or {}).items():
            if mapping[field] is None:
                mapping[field] = path
    needed = RETURNS[kind]
    if mapping[needed] is None:
        kind_of = type(result).__name__
        raise ShapeMismatch(
            f"no {needed} found in the result, a {kind_of}: {_excerpt(result)}", needed, None, _names(result)
        )
    return mapping, warnings


# --- applying -------------------------------------------------------------------------------------------------


def _need(result: Any, field: str, path: str, wanted: Any, what: str) -> Any:
    value = _get(result, path)
    if not isinstance(value, wanted):
        missing = value is _MISSING
        seen = result if missing else value
        problem = "nothing there" if missing else f"a {type(value).__name__}, not {what}"
        raise ShapeMismatch(f"{field} at {path!r} is {problem}: {_excerpt(seen)}", field, path, _names(seen))
    return value


def _documents(result: Any, mapping: dict[str, Optional[str]], warnings: list[str]) -> list[dict[str, Any]]:
    items = _need(result, "documents", mapping.get("documents") or ".", (list, tuple), "a list")
    documents: list[dict[str, Any]] = []
    lacking = dict.fromkeys(("id", "score", "metadata"), 0)
    for index, item in enumerate(items):
        path = mapping.get("content")
        if path is None:
            found = _item_mapping(item, [])
            path = (found or {}).get("content") or "content"
        content = _get(item, path)
        if not isinstance(content, str):
            what = "missing" if content is _MISSING else f"a {type(content).__name__}"
            message = f"content at {path!r} of item {index} is {what}: {_excerpt(item)}"
            raise ShapeMismatch(message, "content", path, _names(item))
        values: dict[str, Any] = {}
        for field in lacking:
            path = mapping.get(field)
            value = _MISSING if path is None else _plain_number(_get(item, path))
            values[field] = None if value is _MISSING else value
            if path is not None and value is _MISSING:
                lacking[field] += 1
        identity = values["id"]
        if isinstance(identity, int):
            identity = to_json_safe(identity)
        metadata = to_json_safe(values["metadata"])
        documents.append(
            {
                "id": hashlib.sha256(content.encode("utf-8", "replace")).hexdigest()[:16]
                if identity is None
                else _utf8(str(identity)),
                "content": _utf8(content),
                "score": to_json_safe(values["score"]) if _is_number(values["score"]) else None,
                "metadata": metadata if isinstance(metadata, dict) else {},
            }
        )
    for field, count in lacking.items():
        if count:
            warnings.append(f"{field} at {mapping[field]!r} is missing in {count} of {len(documents)} documents")
    return documents


def _given(result: Any, path: str) -> list[str]:
    """What the model had in front of it: one text, or one for each passage. Empty if that was nothing."""
    value = _get(result, path)
    if isinstance(value, str):
        return [_utf8(value)] if value else []
    problem = "is missing" if value is _MISSING else f"is of type {type(value).__name__}"
    if isinstance(value, (list, tuple)):
        place = next((place for place, text in enumerate(value) if not isinstance(text, str)), None)
        if place is None:
            return [_utf8(text) for text in value]
        problem = f"holds an item of type {type(value[place]).__name__}, at place {place}"
    found = result if value is _MISSING else value
    message = f"output.given at {path!r} {problem}, and must be a text or a list of texts: {_excerpt(found)}"
    raise ShapeMismatch(message, "given", path, _names(found))


def apply(kind: str, result: Any, mapping: dict[str, Optional[str]]) -> tuple[dict[str, Any], list[str]]:
    """The canonical fields as JSON-safe data."""
    warnings: list[str] = []
    if kind in ("retrieve", "rerank"):
        return {"documents": _documents(result, mapping, warnings)}, warnings
    if kind == "evaluate":
        path = mapping.get("scores") or "."
        numbers = _numbers(_get(result, path))
        if not numbers:
            raise ShapeMismatch(f"no numbers at {path!r}: {_excerpt(result)}", "scores", path, _names(result))
        return {"scores": to_json_safe(numbers)}, warnings
    data: dict[str, Any] = {"answer": _utf8(_need(result, "answer", mapping.get("answer") or ".", str, "text"))}
    if mapping.get("documents"):
        try:
            data["documents"] = _documents(result, mapping, warnings)
        except ShapeMismatch as problem:
            warnings.append(f"the answer's sources could not be read: {problem}")
    given = mapping.get("given")
    if given is not None:
        data["given"] = _given(result, given)
    return data, warnings


# --- making values JSON-safe ----------------------------------------------------------------------------------


def _utf8(text: str) -> str:
    """Half a surrogate pair, common in text taken from PDFs, can't be sent to a client."""
    return text if text.isascii() else text.encode("utf-8", "replace").decode("utf-8")


def _text(value: Any) -> str:
    try:
        text = repr(value)
    except Exception:  # noqa: BLE001 - target code
        text = f"<{type(value).__name__}>"
    return _utf8(re.sub(r" at 0x[0-9A-Fa-f]+", "", text)[:200])


def to_json_safe(value: Any, _depth: int = 0) -> Any:
    """A value that `json.dumps(..., allow_nan=False)` accepts. Never raises."""
    try:
        return _safe(value, _depth)
    except Exception:  # noqa: BLE001 - target code can do anything
        return _text(value)


def _safe(value: Any, depth: int) -> Any:
    if value is None or type(value) is bool:
        return value
    if isinstance(value, enum.Enum):
        return to_json_safe(value.value, depth + 1)
    if isinstance(value, str):
        return _utf8(str(value))
    if isinstance(value, int):  # one that fits no float is as unusable as infinity
        return int(value) if abs(value) <= sys.float_info.max else None
    if isinstance(value, (float, decimal.Decimal)):
        number = _plain_number(value)
        return float(number) if math.isfinite(number) else None
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, os.PathLike):
        return os.fspath(value) if isinstance(os.fspath(value), str) else _text(value)
    if depth >= MAX_DEPTH:
        return _text(value) if not isinstance(value, (dict, list, tuple, set)) else "..."
    if isinstance(value, dict):
        return {_utf8(str(key)): to_json_safe(item, depth + 1) for key, item in list(value.items())}
    if isinstance(value, (set, frozenset)):  # in an order that is the same in every process
        return sorted((to_json_safe(item, depth + 1) for item in value), key=repr)
    if isinstance(value, (list, tuple)):
        return [to_json_safe(item, depth + 1) for item in list(value)]
    number = _plain_number(value)
    if number is not value:
        return to_json_safe(number, depth + 1)
    if callable(getattr(value, "tolist", None)):
        return to_json_safe(value.tolist(), depth + 1)
    if not isinstance(value, type):
        if callable(getattr(value, "model_dump", None)):
            return to_json_safe(value.model_dump(), depth + 1)
        if dataclasses.is_dataclass(value):
            fields = {f.name: getattr(value, f.name, None) for f in dataclasses.fields(value)}
            return to_json_safe(fields, depth)
    return _text(value)
