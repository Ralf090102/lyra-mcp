"""How the MCP results cut text. What needs a client is in tests/integration/test_stdio.py."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from lyra.engine import StageRun
from lyra.mcp_models import DocumentText, StageResult
from lyra.models import Document, StageOutput


def shown(max_chars: int, content: str = "abc", **metadata: Any) -> dict[str, Any]:
    document = Document(id="1", content=content, score=0.5, metadata=metadata)
    before = document.model_copy(deep=True)
    result = DocumentText.of(document, max_chars).model_dump()
    assert document == before
    return {name: value for name, value in result.items() if name not in ("id", "score")}


@pytest.mark.parametrize(
    ("max_chars", "content", "expected"),
    [
        (3, "abc", {"content": "abc"}),
        (3, "abcd", {"content": "abc", "truncated": True, "length": 4}),
        (0, "abcdefgh", {"content": "abcdefgh"}),
        (2, "日本語", {"content": "日本", "truncated": True, "length": 3}),
        (3, "", {"content": ""}),
    ],
)
def test_a_document_is_cut_to_so_many_characters(max_chars: int, content: str, expected: dict[str, Any]) -> None:
    assert shown(max_chars, content) == expected


def test_a_long_metadata_value_marks_the_document() -> None:
    """Fed back, the document would lose the rest of the value."""
    assert shown(4, page="12345", source="a.md") == {
        "content": "abc",
        "metadata": {"page": "1234", "source": "a.md"},
        "truncated": True,
        "length": 3,
        "metadata_lengths": {"page": 5},
    }


def test_the_arguments_of_a_run_are_shown_and_long_text_in_them_is_cut() -> None:
    args = {"k": 5, "prompt": "é" * 10_000, "filter": {"lang": ["x" * 201, "y" * 200]}}
    before = copy.deepcopy(args)
    run = StageRun("r1", "p", "generate", StageOutput(answer="a", seconds=1, cold=False), args, [], "d")
    shown = StageResult.of(run, 500).model_dump()
    assert shown["args"] == {"k": 5, "prompt": "é" * 200 + "…", "filter": {"lang": ["x" * 200 + "…", "y" * 200]}}
    assert args == before


def test_metadata_that_is_not_text() -> None:
    """A cut number would be another number. A nested value is as long as its JSON text, whatever it holds."""
    plain = {"year": 2026, "ratio": 0.123456, "draft": False, "parent": None}
    assert shown(3, **plain) == {"content": "abc", "metadata": plain}
    small: dict[str, Any] = {"tags": ["a", "b"], "where": {"page": 1}}
    assert shown(20, **small) == {"content": "abc", "metadata": small}
    vector = shown(20, vector=[0.25] * 1000, where={"書": "本" * 30})
    assert vector["metadata"] == {"vector": "[0.25, 0.25, 0.25, 0", "where": '{"書": "本本本本本本本本本本本本本'}
    assert vector["metadata_lengths"] == {"vector": 6000, "where": 39} and vector["truncated"] is True
    assert shown(0, vector=[0.25] * 1000)["metadata"] == {"vector": [0.25] * 1000}


@pytest.mark.parametrize(
    ("max_chars", "answer", "expected"),
    [
        (5, "short", {"answer": "short"}),
        (5, "longer", {"answer": "longe", "truncated": True, "length": 6}),
        (0, "longer", {"answer": "longer"}),
        (5, "", {"answer": ""}),
    ],
)
def test_an_answer_is_cut_like_a_document(max_chars: int, answer: str, expected: dict[str, Any]) -> None:
    output = StageOutput(answer=answer, seconds=1.23456, cold=False)
    run = StageRun("r1", "p", "generate", output, {}, [], "d")
    told = {"run_id": "r1", "stage": "generate", "seconds": 1.235, "cold": False}
    assert StageResult.of(run, max_chars).model_dump() == told | expected
