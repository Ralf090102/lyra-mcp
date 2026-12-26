"""Real LangChain and LlamaIndex objects behind stages that a manifest alone describes: no hook, no network, no model."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

from lyra.manifest import load_manifest
from lyra.models import Document
from tests.unit.test_worker import TARGETS, Worker

pytestmark = [pytest.mark.frameworks, pytest.mark.timeout(240)]

MANIFEST = f"""
schema = 1
name = "frameworks"
root = '{TARGETS.as_posix()}'
python = '{Path(sys.executable).as_posix()}'

[stages.invoke]
kind = "retrieve"
call = "langchain_rag:retriever.invoke"
input = {{ query = "input" }}

[stages.scored]
kind = "retrieve"
call = "langchain_rag:store.similarity_search_with_score"
input = {{ query = "query" }}
args = {{ k = 2 }}

[stages.llama]
kind = "retrieve"
call = "llama_rag:retriever.retrieve"
input = {{ query = "str_or_query_bundle" }}
"""


@pytest.mark.parametrize(
    ("name", "framework", "scores", "content"),
    [
        ("invoke", "langchain_core", [None, None], "page_content"),
        ("scored", "langchain_core", [1.0, 0.5**0.5], "0.page_content"),
        ("llama", "llama_index", [1.0, 0.5**0.5], "node.text"),
    ],
)
def test_a_framework_returns_canonical_documents(
    tmp_path: Path, name: str, framework: str, scores: list[Any], content: str
) -> None:
    """The query names cats and dogs: the dog text holds both, the cat text one of the two."""
    pytest.importorskip(framework)
    file = tmp_path / "frameworks.toml"
    file.write_text(MANIFEST, encoding="utf-8")
    stage = load_manifest(file).stages[name]
    assert stage.call
    worker = Worker(TARGETS, tmp_path / "stderr.txt", {}, patience=200)
    try:
        described = worker.good("describe", stage.call, takes=stage.input)
        assert [param["name"] for param in described["params"] if param["bound_to"] == "query"] == [
            stage.input["query"]
        ]
        data = worker.good("call", stage.call, takes=stage.input, args=stage.args, input={"query": "a cat and a dog"})
    finally:
        worker.close()
    dogs, cats = (Document.model_validate(document) for document in data["documents"])
    assert (dogs.id, dogs.content, dogs.metadata) == ("dogs", "Dogs chase cats.", {"page": 3})
    assert (cats.id, cats.content, cats.metadata) == ("cats", "Cats purr.", {"page": 2})
    assert [dogs.score, cats.score] == [pytest.approx(score) for score in scores]
    assert data["mapping"]["content"] == content
