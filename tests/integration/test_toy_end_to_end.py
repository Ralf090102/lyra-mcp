"""The toy RAG through the engine and real worker processes: nothing here is faked."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest

from lyra.engine import Engine
from lyra.errors import ContractError
from tests.toy import TOY_ROOT, events, make_home

QUESTION = {"query": "Do cats purr or do dogs bark?"}
REFERENCE = "Cats purr when they are happy"


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """A home whose toy project is a copy, so a test can change the target."""
    root = tmp_path / "toy rag"
    shutil.copytree(TOY_ROOT, root, ignore=shutil.ignore_patterns("__pycache__"))
    return make_home(tmp_path, root)


@pytest.fixture
def engine(home: Path) -> Iterator[Engine]:
    engine = Engine(home)
    yield engine
    engine.close()


def check(engine: Engine, stage: str, given: dict[str, object], **more: str) -> str:
    """What `lyra check` does for one stage."""
    description = engine.describe("toy", stage, live=True).description
    run = engine.run_stage("toy", stage, given, use_lock=False, **more)
    engine.record_check("toy", stage, description, run)
    return run.run_id


def test_the_whole_pipeline(engine: Engine, home: Path) -> None:
    run = engine.run_pipeline("toy", "full", {**QUESTION, "reference": REFERENCE})
    assert run.status == "ok", run.error
    retrieve, rerank, generate, evaluate = run.steps
    assert retrieve.output.documents and rerank.output.documents and generate.output.documents
    # Both share two of the question's six words. The reranker puts the shorter one first.
    assert [(d.id, round(d.score or 0, 3)) for d in retrieve.output.documents] == [("cat", 0.333), ("dog", 0.333)]
    assert [(d.id, d.score) for d in rerank.output.documents] == [("dog", 1.0), ("cat", 0.5)]
    assert rerank.output.documents[0].metadata["source"] == "dog.txt"
    assert generate.output.answer == "Dogs bark at strangers. A dog learns its name within days."
    # The generator returns 20-character previews; the evaluator has to see the reranker's full documents.
    assert all(len(document.content) == 23 for document in generate.output.documents)
    full = sum(len(document.content) for document in retrieve.output.documents)
    assert evaluate.output.scores == {"overlap": 0.0, "context_chars": full} and full > 900
    assert [step.output.cold for step in run.steps] == [True] * 4

    again = engine.run_pipeline("toy", "query", QUESTION)
    assert [step.output.cold for step in again.steps] == [False] * 2
    assert sorted(event for event in events(home) if event.startswith("build")) == [
        "build generator",
        "build reranker",
        "build retriever",
    ]


def test_a_failed_step_keeps_the_others_and_can_be_done_again(engine: Engine) -> None:
    run = engine.run_pipeline("toy", "full", {**QUESTION, "reference": REFERENCE}, {"generate": {"model": "gone"}})
    assert (run.status, run.failed_step) == ("failed", "generate")
    assert run.error and "RuntimeError during call: model 'gone' is not installed" in run.error.text
    assert [step.stage for step in run.steps] == ["retrieve", "rerank"]
    answer = engine.run_stage("toy", "generate", QUESTION, documents_from=run.steps[1].run_id)
    assert answer.output.answer and answer.output.answer.startswith("Dogs bark")


def test_a_target_that_changes_after_its_check(engine: Engine, home: Path, tmp_path: Path) -> None:
    """What happened to Orion: its `query` lost a parameter, and Lyra found out from a TypeError. (D9)"""
    first = check(engine, "retrieve", dict(QUESTION))
    check(engine, "rerank", dict(QUESTION), documents_from=first)
    assert engine.projects()[0].locks == {
        "retrieve": "checked",
        "rerank": "checked",
        "generate": "unchecked",
        "evaluate": "unchecked",
    }
    assert engine.run_pipeline("toy", "query", QUESTION).steps[0].warnings == []

    source = tmp_path / "toy rag" / "toy" / "search.py"
    code = source.read_text(encoding="utf-8")
    assert ", formatted: bool = False" in code
    code = code.replace(", formatted: bool = False", "").replace("if formatted:", "if False:")
    source.write_text(code, encoding="utf-8")
    assert engine.stop("toy") is True

    run = engine.run_stage("toy", "retrieve", dict(QUESTION))
    assert run.output.documents and "`formatted` is gone" in run.warnings[0]
    built = len(events(home))
    with pytest.raises(ContractError, match="no longer has `formatted`"):
        engine.run_stage("toy", "retrieve", dict(QUESTION), {"formatted": True})
    assert len(events(home)) == built  # the target wasn't called


def test_a_locked_shape_is_used_as_it_is(engine: Engine) -> None:
    check(engine, "retrieve", dict(QUESTION))
    run = engine.run_stage("toy", "retrieve", dict(QUESTION))
    assert run.warnings == [] and run.output.mapping.id == "document_id"
    assert engine.describe("toy", "retrieve").live is False
