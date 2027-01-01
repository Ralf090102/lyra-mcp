"""Finding canonical fields in whatever a RAG returns. Shapes copied from real targets say so."""

from __future__ import annotations

import json
import math
import os
import random
import subprocess
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest

from lyra.models import StageOutput
from lyra.worker import shape
from lyra.worker.shape import ShapeMismatch, apply, detect, to_json_safe


def read(kind: str, result: Any, given: dict[str, str] | None = None) -> dict[str, Any]:
    mapping, _ = detect(kind, result, given)
    data, _ = apply(kind, result, mapping)
    return data


class OrionResult:
    """Orion's and WiQAS's SearchResult: the attribute is `document_id`."""

    def __init__(self, document_id: str, content: str, metadata: dict[str, Any], score: float) -> None:
        self.document_id, self.content, self.metadata, self.score = document_id, content, metadata, score

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.document_id}


@dataclass
class LangChainDocument:
    page_content: str
    metadata: dict[str, Any]
    id: str | None = None


@dataclass
class NodeWithScore:
    node: Any
    score: float


A = {"id": "a", "content": "cats purr", "score": 0.9, "metadata": {"page": 1}}
B = {"id": "b", "content": "dogs bark", "score": 0.4, "metadata": {"page": 2}}
OBJECTS = [OrionResult("a", "cats purr", {"page": 1}, 0.9), OrionResult("b", "dogs bark", {"page": 2}, 0.4)]
PAIRS = [
    (LangChainDocument("cats purr", {"page": 1}, "a"), 0.9),
    (LangChainDocument("dogs bark", {"page": 2}, "b"), 0.4),
]
NODES = [
    NodeWithScore(SimpleNamespace(node_id="a", text="cats purr", metadata={"page": 1}), 0.9),
    NodeWithScore(SimpleNamespace(node_id="b", text="dogs bark", metadata={"page": 2}), 0.4),
]


@pytest.mark.parametrize(
    "result",
    [
        [A, B],
        OBJECTS,
        (OBJECTS, SimpleNamespace(total=1.2)),  # Orion's query()
        {"results": OBJECTS, "timing": {"total": 1.2}},  # WiQAS with include_timing
        SimpleNamespace(results=OBJECTS, took=3),
        {"tags": ["x", "y"], "errors": [], "data": {"hits": [A, B]}},
        PAIRS,
        NODES,
    ],
    ids=["dicts", "objects", "tuple", "dict", "attribute", "nested", "langchain-pairs", "llamaindex-nodes"],
)
def test_the_same_documents_come_out_of_every_shape(result: Any) -> None:
    assert read("retrieve", result) == {"documents": [A, B]}


def test_strings_are_their_own_content_and_get_stable_ids() -> None:
    documents = read("retrieve", ["cats purr", "dogs bark"])["documents"]
    assert [d["content"] for d in documents] == ["cats purr", "dogs bark"]
    assert documents[0]["id"] == read("retrieve", ["cats purr"])["documents"][0]["id"] != documents[1]["id"]
    assert documents[0]["score"] is None and documents[0]["metadata"] == {}


def test_orions_http_body_has_no_id_and_gets_one() -> None:
    body = {"results": [{"content": "cats purr", "score": 0.9, "metadata": {}}], "total_results": 1, "query": "cats"}
    (document,) = read("retrieve", body)["documents"]
    assert document["content"] == "cats purr" and len(document["id"]) == 16


@pytest.mark.parametrize("given", [None, {"documents": "."}])
def test_an_error_sentence_in_place_of_documents_is_shown(given: dict[str, str] | None) -> None:
    """WiQAS answers with a string when its search fails; the caller has to see that string."""
    with pytest.raises(ShapeMismatch, match="collection wiqas not found"):
        read("retrieve", "An error occurred while processing your query: collection wiqas not found", given)


def test_a_locked_mapping_shows_the_error_sentence_too() -> None:
    with pytest.raises(ShapeMismatch, match="No results found") as caught:
        apply("retrieve", "No results found for your query.", {"documents": ".", "content": "content"})
    assert caught.value.field == "documents"


def test_an_empty_list_is_an_answer_with_a_warning() -> None:
    mapping, warnings = detect("retrieve", ([], {"took": 1}))
    assert mapping["documents"] == "0" and mapping["content"] is None
    assert any("unproven" in warning for warning in warnings)
    assert apply("retrieve", ([], {"took": 1}), mapping)[0] == {"documents": []}


def test_an_empty_list_with_a_telling_name_wins() -> None:
    assert detect("retrieve", {"errors": [], "results": []})[0]["documents"] == "results"


def test_an_empty_list_under_any_other_name_is_not_the_documents() -> None:
    """Locked, `errors` would be read as the sources of every later answer."""
    assert read("generate", {"answer": "Cats purr.", "errors": []}) == {"answer": "Cats purr."}
    assert read("generate", {"answer": "a", "errors": [], "sources": []}) == {"answer": "a", "documents": []}
    with pytest.raises(ShapeMismatch, match="no documents found"):
        read("retrieve", {"status": "failed", "warnings": []})


CITED = "[Von: Käse.pdf]\nCats purr.\n\n"


@pytest.mark.parametrize(
    ("context", "given"),
    [(CITED, [CITED]), ([CITED, "Dogs bark."], [CITED, "Dogs bark."]), ((CITED,), [CITED]), ([], []), ("", [])],
    ids=["text", "list", "tuple", "nothing", "empty text"],
)
def test_what_the_model_was_given_is_read_where_the_manifest_says(context: Any, given: list[str]) -> None:
    result = {"answer": "They purr.", "sent": {"context": context}}
    data = read("generate", result, {"given": "sent.context"})
    assert (data["answer"], data["given"]) == ("They purr.", given)


@pytest.mark.parametrize(
    ("result", "seen"),
    [
        ({"answer": "a", "context": ["Cats", 3]}, "holds an item of type int, at place 1"),
        ({"answer": "a", "context": {"text": "Cats"}}, "is of type dict"),
        ({"answer": "a", "context": None}, "is of type NoneType"),
        ({"answer": "a", "contexts": ["Cats"]}, "is missing"),
    ],
    ids=["number in the list", "dict", "null", "missing"],
)
def test_anything_else_in_place_of_what_was_given_is_an_error(result: Any, seen: str) -> None:
    """Judged against a guess, right additions would count as made up."""
    with pytest.raises(ShapeMismatch) as caught:
        read("generate", result, {"given": "context"})
    assert str(caught.value).startswith(f"output.given at 'context' {seen}"), caught.value
    assert (caught.value.field, caught.value.path) == ("given", "context")


def test_what_the_model_was_given_is_never_guessed() -> None:
    result = {"answer": "They purr.", "given": ["Cats purr."], "context": "Cats purr."}
    mapping, _ = detect("generate", result)
    assert mapping["given"] is None and "given" not in read("generate", result)


def test_what_is_given_wins_and_the_rest_is_detected() -> None:
    result = {"best": [A], "all": [A, B]}
    mapping, _ = detect("retrieve", result, {"documents": "all"})
    assert mapping["documents"] == "all" and mapping["content"] == "content"
    assert len(read("retrieve", result, {"documents": "all"})["documents"]) == 2


@pytest.mark.parametrize("given", [{"content": "body_text"}, {"content": "body_text", "documents": "found"}])
def test_a_given_content_path_is_enough_for_an_unusual_name(given: dict[str, str]) -> None:
    result = {
        "related": [{"text": "not this one"}],
        "found": [{"body_text": "cats purr", "id": "a", "score": 0.9, "metadata": {"page": 1}}],
    }
    assert read("retrieve", result, given) == {"documents": [A]}


def test_a_given_content_path_reaches_into_a_pair() -> None:
    pairs = [({"body_text": "cats purr", "id": "a", "metadata": {"page": 1}}, 0.9)]
    assert read("retrieve", pairs, {"content": "0.body_text"}) == {"documents": [A]}


def test_given_positions_read_a_plain_row() -> None:
    given = {"id": "0", "content": "1", "score": "2"}
    (document,) = read("retrieve", [("a", "cats purr", 0.9)], given)["documents"]
    assert (document["id"], document["content"], document["score"]) == ("a", "cats purr", 0.9)


def test_a_wrong_content_path_is_answered_with_the_names_there_are() -> None:
    with pytest.raises(ShapeMismatch, match=r"content at 'txet' of item 0 is missing") as caught:
        read("retrieve", [{"text": "cats purr"}], {"content": "txet"})
    assert caught.value.found == ["text"]


def test_a_rerankers_own_score_wins_over_the_retrievers() -> None:
    both = [{"content": "cats purr", "score": 0.4, "rerank_score": 0.98}]
    assert read("rerank", both)["documents"][0]["score"] == 0.98
    assert read("retrieve", both)["documents"][0]["score"] == 0.4


def test_a_score_that_holds_no_number_gives_way_to_one_that_does() -> None:
    mapping, warnings = detect("retrieve", [{"content": "cats purr", "score": None, "similarity": 0.9}])
    assert mapping["score"] == "similarity" and warnings == []
    unscored, _ = detect("retrieve", [{"content": "cats purr", "score": None}])
    assert unscored["score"] == "score"  # a later document may have one


def test_two_different_contents_are_reported() -> None:
    mapping, warnings = detect("retrieve", [{"content": "short", "text": "the long form"}])
    assert mapping["content"] == "content"
    assert any("content" in warning and "text" in warning for warning in warnings)


def test_a_method_named_text_is_not_content() -> None:
    """langchain-core 0.3's BaseMessage has a `text()` method beside its `content`."""

    class Message:
        content = "the answer"

        def text(self) -> str:
            return "wrong"

    assert read("generate", Message())["answer"] == "the answer"


def test_a_method_named_score_is_not_a_score() -> None:
    class Chunk:
        text = "cats purr"

        def score(self) -> float:
            return 1.0

    mapping, _ = detect("retrieve", [Chunk()])
    assert mapping["score"] is None


def test_a_document_without_content_is_named_by_its_position() -> None:
    with pytest.raises(ShapeMismatch, match=r"item 1") as caught:
        read("retrieve", [A, {"id": "b", "body_text": "x"}])
    assert caught.value.path == "content" and "body_text" in caught.value.found


def test_odd_values_in_optional_fields_do_not_fail() -> None:
    mapping = {"documents": ".", "content": "content", "id": "id", "score": "score", "metadata": "metadata"}
    data, warnings = apply("retrieve", [{"content": "x", "id": 7, "metadata": None}, {"content": "y"}], mapping)
    assert data["documents"][0] == {"id": "7", "content": "x", "score": None, "metadata": {}}
    assert len(data["documents"][1]["id"]) == 16
    assert any("score" in warning and "2 of 2" in warning for warning in warnings)


def test_a_field_that_the_first_document_lacks_is_found_in_a_later_one() -> None:
    first, second = read("retrieve", [{"content": "cats purr", "metadata": None}, B])["documents"]
    assert second == B
    assert (first["score"], first["metadata"]) == (None, {}) and len(first["id"]) == 16


def test_an_unset_score_means_the_target_has_none() -> None:
    data, warnings = apply("retrieve", [A], {"documents": ".", "content": "content", "id": "id"})
    assert data["documents"][0]["score"] is None and warnings == []


@dataclass
class OrionGenerationResult:
    answer: str
    sources: list[dict[str, Any]]
    query_type: str = "general"
    metadata: dict[str, Any] = field(default_factory=dict)


def test_orions_generation_result() -> None:
    result = OrionGenerationResult(
        "Drylab 3.0 launches in May.", [{"index": 1, "text": "launch in May...", "score": 0.8}]
    )
    data = read("generate", result)
    assert data["answer"] == "Drylab 3.0 launches in May."
    assert data["documents"][0]["content"] == "launch in May..."


def test_wiqas_generator_dict_and_a_plain_string() -> None:
    assert read("generate", {"query": "q", "answer": "Bayanihan ay...", "timing": None}) == {
        "answer": "Bayanihan ay..."
    }
    assert read("generate", {"query": "q", "answer": "a", "contexts": ["c1"]})["documents"][0]["content"] == "c1"
    assert read("generate", {"answer": "a", "tags": ["not a document"]}) == {"answer": "a"}
    assert read("generate", "just text") == {"answer": "just text"}


def test_no_answer_shows_what_came_back() -> None:
    with pytest.raises(ShapeMismatch, match="status.*busy"):
        read("generate", {"status": "busy"})


@dataclass
class RagasResult:
    """WiQAS's ragas_fixed.EvaluationResult."""

    question: str
    faithfulness: float | None
    answer_similarity: float | None
    overall_score: float
    passed: bool = True
    model_used: str = "mistral:latest"


def test_scores_are_the_same_from_an_object_and_a_dict() -> None:
    result = RagasResult("q", None, 0.697, 0.697)
    expected = {"scores": {"faithfulness": None, "answer_similarity": 0.697, "overall_score": 0.697, "passed": 1}}
    assert read("evaluate", result) == read("evaluate", asdict(result)) == expected
    assert read("evaluate", {"scores": {"hit": 1}, "elapsed": 2.5}) == {"scores": {"hit": 1}}


def test_yes_and_no_are_scores() -> None:
    assert read("evaluate", {"correct": True, "cited": False, "clear": None, "judge": "x"}) == {
        "scores": {"correct": 1, "cited": 0, "clear": None}
    }
    numpy_like = SimpleNamespace(item=lambda: True)
    assert read("evaluate", {"correct": numpy_like}) == {"scores": {"correct": 1}}
    assert read("evaluate", {"scores": {"correct": False}}) == {"scores": {"correct": 0}}
    data, _ = apply("evaluate", {"deep": {"correct": True}}, {"scores": "deep"})
    assert data == {"scores": {"correct": 1}}


def test_a_flag_beside_the_numbers_isnt_taken_for_the_score() -> None:
    """`ok` alone would hide that the real ones are a level below, which `output.scores` has to say."""
    for result in ({"ok": True, "metrics": {"exact": 0.5}}, {"ok": True, "metrics": SimpleNamespace(exact=0.5)}):
        with pytest.raises(ShapeMismatch, match="no scores found"):
            read("evaluate", result)
    assert read("evaluate", {"ok": True, "metrics": {"judge": "x"}}) == {"scores": {"ok": 1}}


def test_json_safe_never_raises_and_always_dumps() -> None:
    class Bad:
        def __repr__(self) -> str:
            raise RuntimeError("no")

    loop: dict[str, Any] = {}
    loop["self"] = loop
    number = SimpleNamespace(item=lambda: 0.5)
    value = {
        "when": datetime(2026, 12, 25, 12, 0),
        "nan": math.nan,
        "inf": [math.inf, -math.inf],
        "path": Path("a") / "b",
        "set": {1},
        "loop": loop,
        "bad": Bad(),
        "number": number,
        3: b"bytes",
        "data": A | {"doc": LangChainDocument("x", {})},
    }
    safe = to_json_safe(value)
    json.dumps(safe, allow_nan=False)
    assert safe["when"] == "2026-12-25T12:00:00"
    assert safe["nan"] is None and safe["inf"] == [None, None] and safe["set"] == [1] and safe["number"] == 0.5
    assert safe["data"]["doc"]["page_content"] == "x"


HUGE = 10**5000  # json refuses to write it, and 10**400 fits no float


@pytest.mark.parametrize(
    ("kind", "result", "expected"),
    [
        ("retrieve", [{"text": "a", "id": "1", "score": 10**400}], {"score": None}),
        ("retrieve", [{"text": "a", "id": "1", "metadata": {"n": HUGE}}], {"metadata": {"n": None}}),
        ("retrieve", [{"text": "a\ud800b", "id": "1"}], {"content": "a?b"}),
        ("retrieve", [{"text": "a", "id": "x\ud800"}], {"id": "x?"}),
        ("retrieve", [{"text": "a", "metadata": {"k\udce9": "v\udce9"}}], {"metadata": {"k?": "v?"}}),
        ("generate", {"answer": "x\ud83d"}, {"answer": "x?"}),
        ("evaluate", {"a": 10**400, "b": Decimal("1e400"), "c": 1}, {"scores": {"a": None, "b": None, "c": 1}}),
    ],
)
def test_what_json_or_utf8_cannot_hold(kind: str, result: Any, expected: dict[str, Any]) -> None:
    """Text taken from PDFs often holds half a surrogate pair, which can't be sent to a client."""
    mapping, _ = detect(kind, result)
    data, _ = apply(kind, result, mapping)
    output = StageOutput.model_validate({**data, "mapping": mapping, "seconds": 1, "cold": False})
    json.loads(output.model_dump_json())
    seen = data["documents"][0] if kind == "retrieve" else data
    assert {key: seen[key] for key in expected} == expected


def test_a_database_row_with_decimal_and_uuid_values() -> None:
    key = UUID("12345678-1234-5678-1234-567812345678")
    row = {"id": key, "text": "a", "score": Decimal("0.9"), "metadata": {"owner": key}}
    assert read("retrieve", [row])["documents"][0] == {
        "id": str(key),
        "content": "a",
        "score": 0.9,
        "metadata": {"owner": str(key)},
    }


@pytest.mark.parametrize("key", ["\u00b2", "9" * 5000, "\u0663"])
def test_a_key_that_only_looks_like_a_position(key: str) -> None:
    """str.isdigit() accepts more than int() does."""
    assert read("retrieve", {key: 1, "results": [{"content": "a"}]})["documents"][0]["content"] == "a"
    with pytest.raises(ShapeMismatch):
        apply("retrieve", [["a"]], {"documents": key})


def test_an_id_too_long_to_write_is_replaced() -> None:
    mapping, _ = detect("retrieve", [{"text": "a", "id": HUGE}])
    data, _ = apply("retrieve", [{"text": "a", "id": HUGE}], mapping)
    assert len(data["documents"][0]["id"]) == 16


def test_a_set_of_strings_comes_out_in_one_order() -> None:
    """Its own order differs between processes, and a default that is a set would look changed after each restart."""
    code = "from lyra.worker.shape import to_json_safe; print(to_json_safe({'pdf', 'txt', 'md', 'html', 'csv'}))"
    runs = [
        subprocess.run([sys.executable, "-c", code], env={**os.environ, "PYTHONHASHSEED": seed}, capture_output=True)
        for seed in ("1", "2")
    ]
    assert runs[0].stdout == runs[1].stdout != b""


def test_json_safe_text_of_an_object_is_the_same_twice() -> None:
    """A default like `object()` is stored in the lock; its memory address must not look like a change."""
    assert to_json_safe(object()) == to_json_safe(object())


WRAPPINGS: list[Callable[[list[Any]], Any]] = [
    lambda found: found,
    lambda found: (found, {"total": 1.2}),
    lambda found: {"tags": ["x"], "errors": [], "facets": [{"name": "a"}], "anything": found},
    lambda found: SimpleNamespace(took=3, warnings=[], anything=found),
    lambda found: {"status": "ok", "outer": {"next": None, "anything": found}},
]
FORMS: list[Callable[[dict[str, Any], float], Any]] = [
    lambda fields, score: {**fields, "score": score},
    lambda fields, score: SimpleNamespace(**fields, score=score),
    lambda fields, score: (fields, score),
    lambda fields, score: SimpleNamespace(node=SimpleNamespace(**fields), score=score),
]


@pytest.mark.parametrize("kind", ["retrieve", "rerank", "generate"])
def test_no_field_is_lost_under_any_known_name_in_any_form(kind: str) -> None:
    """And what was found once is found again in the same places."""
    for wrap, form in product(WRAPPINGS, FORMS):
        for content, id, metadata in product(shape.CONTENT, shape.ID, shape.METADATA):
            rows = [form({content: d["content"], id: d["id"], metadata: d["metadata"]}, d["score"]) for d in (A, B)]
            result = {"answer": "yes", "anything": rows} if kind == "generate" else wrap(rows)
            mapping, _ = detect(kind, result)
            assert apply(kind, result, mapping)[0]["documents"] == [A, B], (result, mapping)
            assert detect(kind, result, mapping)[0] == mapping


class Unwilling:
    """Raises whatever it is asked for, as a proxy does whose connection is gone."""

    def __getattr__(self, name: str) -> Any:
        raise RuntimeError(name)


class Endless:
    """Has every attribute, as a mock does."""

    def __getattr__(self, name: str) -> Any:
        return Endless()


def junk(rng: random.Random, depth: int = 0) -> Any:
    if depth > 3 or rng.random() < 0.35:
        values = [None, True, 10**400, math.nan, "", "text", "\ud83d", b"x", Decimal("sNaN"), UUID(int=3), int, len]
        return rng.choice([*values, Unwilling(), Endless(), Int64(7), {1, "a"}, object()])
    names = [*shape.CONTENT, *shape.ID, *shape.SCORE, *shape.METADATA, *shape.ANSWER, "results", "node", "scores", 1]
    items = [junk(rng, depth + 1) for _ in range(rng.randint(0, 4))]
    form = rng.choice(["dict", "object", "list", "tuple"])
    if form in ("dict", "object"):
        fields = {rng.choice(names): item for item in items}
        return fields if form == "dict" else SimpleNamespace(**{str(name): item for name, item in fields.items()})
    return items if form == "list" else tuple(items)


@pytest.mark.parametrize("kind", list(shape.RETURNS))
def test_whatever_comes_back_is_read_or_refused_and_always_sendable(kind: str) -> None:
    for seed in range(2000):
        result = junk(random.Random(seed))
        told: Any
        try:
            mapping, warnings = detect(kind, result)
            told = [apply(kind, result, mapping), mapping, warnings]
        except ShapeMismatch as problem:
            told = [str(problem), problem.field, problem.path, problem.found]
        except Exception as error:
            raise AssertionError(f"seed {seed}: {result!r}") from error
        json.dumps(told, allow_nan=False, ensure_ascii=False).encode()


class Int64:
    """A number as numpy has it: no `int`, and its value behind `item()`. The real one is tested below."""

    def __init__(self, value: int) -> None:
        self.value = value

    def item(self) -> int:
        return self.value


def test_an_id_of_an_array_library_is_kept() -> None:
    (document,) = read("retrieve", [{"content": "cats purr", "id": Int64(7)}])["documents"]
    assert document["id"] == "7"


@pytest.mark.frameworks
def test_numpy_values() -> None:
    numpy = pytest.importorskip("numpy")
    assert to_json_safe({"a": numpy.float32(0.5), "b": numpy.arange(3)}) == {"a": 0.5, "b": [0, 1, 2]}
    row = {"content": "cats purr", "id": numpy.int64(7), "score": numpy.float32(0.5)}
    (document,) = read("retrieve", [row])["documents"]
    assert (document["id"], document["score"]) == ("7", 0.5)


def run_alone(python: str) -> subprocess.CompletedProcess[str]:
    code = (
        "import importlib.util, sys, json; before = set(sys.modules)\n"
        f"spec = importlib.util.spec_from_file_location('_lyra_shape', {shape.__file__!r})\n"
        "module = importlib.util.module_from_spec(spec); sys.modules['_lyra_shape'] = module; spec.loader.exec_module(module)\n"
        "mapping, _ = module.detect('retrieve', [{'text': 'hi'}])\n"
        "names = {n.split('.')[0] for n in set(sys.modules) - before}\n"
        "stdlib = getattr(sys, 'stdlib_module_names', None)\n"
        "print(json.dumps([mapping['content'], sorted(n for n in names if stdlib and n not in stdlib)]))"
    )
    return subprocess.run([python, "-I", "-c", code], capture_output=True, text=True, timeout=30)


def test_it_needs_only_the_standard_library() -> None:
    done = run_alone(sys.executable)
    assert json.loads(done.stdout) == ["text", ["_lyra_shape"]], done.stderr


@pytest.mark.worker_compat
def test_it_runs_on_an_old_python() -> None:
    import os

    old = os.environ.get("LYRA_COMPAT_PYTHON") or pytest.skip("LYRA_COMPAT_PYTHON is not set")
    done = run_alone(old)
    assert json.loads(done.stdout)[0] == "text", done.stderr
