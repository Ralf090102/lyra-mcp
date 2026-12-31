"""The engine, through its public methods, with manifests on disk and a fake in place of the workers.

`Fake` stands in for the real connectors: it runs plain functions in this process and reads their signatures and
results the way a worker does. What it can't prove is that a real worker process or HTTP service behaves like it;
`tests/integration/test_toy_end_to_end.py` and the connectors' own tests do that.
"""

from __future__ import annotations

import contextlib
import inspect
import os
import shutil
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

import pytest

from lyra.engine import UNCHANGED, Engine
from lyra.errors import (
    ContractError,
    InputError,
    LyraError,
    ManifestError,
    NotFoundError,
    ShapeError,
    StageFailed,
    StageTimeout,
    TrialStopped,
    WorkerError,
)
from lyra.lock import read_lock
from lyra.manifest import Manifest, Stage, Variant, load_manifest
from lyra.models import Document, Mapping, Param, StageDescription, StageOutput
from lyra.worker import shape
from tests.toy import make_home

LONG = "Cats purr when they are happy. " * 20
FOUND = [
    {"id": "cat", "content": LONG, "score": 0.9, "metadata": {"page": 1}},
    {"id": "dog", "content": "Dogs bark at strangers, but not at friends.", "score": 0.4, "metadata": {}},
]


def retrieve(query_text: str, k: int = 3, formatted: bool = False) -> Any:
    """Finds what fits."""
    return (FOUND[:k], {"total": 0.01})


def rerank(query: str, search_results: list[dict[str, Any]], top_k: int = 2) -> Any:
    return [{**found, "score": 1.0} for found in reversed(search_results)][:top_k]


def generate(query: str, documents: Any = None, style: str = "plain") -> Any:
    return {"answer": "They purr.", "sources": [{"content": found["content"][:20]} for found in documents or []]}


def evaluate(answer: str, reference: str, contexts: Any = None) -> Any:
    return {"overlap": 0.5, "context_chars": sum(len(found["content"]) for found in contexts or [])}


class Fake:
    """A connector and its target, as strict as the contract: one request at a time, and `stop` is final.

    `calls` and `described` hold what reached the target, `starts` and `stops` how often a worker was started and
    `stop` was called.
    """

    def __init__(self, manifest: Manifest, functions: dict[str, Any]) -> None:
        self.manifest, self.functions = manifest, functions
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.detected: list[bool] = []
        self.described: list[str] = []
        self.waiting = self.starts = self.stops = 0
        self.running = self.busy = self.ended = False
        self.changed = threading.Condition()
        self.stopping: Callable[[], Any] = lambda: None  # what a stop has to wait for

    def _request[T](self, work: Callable[[], T]) -> T:
        """Do the work as a worker process does: on its own, after those that came first, until it is killed."""
        with self.changed:
            self.waiting += 1
            self.changed.wait_for(lambda: self.ended or not self.busy)
            self.waiting -= 1
            if self.ended:
                raise WorkerError("the worker was stopped; nothing was run")
            if not self.running:
                self.running, self.starts = True, self.starts + 1
            self.busy = True
        done: list[tuple[Any, Exception | None]] = []

        def run() -> None:
            try:
                done.append((work(), None))
            except Exception as error:  # noqa: BLE001 - raised again below, for the caller
                done.append((None, error))
            with self.changed:
                self.changed.notify_all()

        threading.Thread(target=run, daemon=True).start()
        with self.changed:
            self.changed.wait_for(lambda: self.ended or done)
            self.busy = False
            result, error = done[0] if done else (None, WorkerError("the worker was stopped during the call"))
            if isinstance(error, WorkerError) or (isinstance(error, StageTimeout) and error.ran_s):
                self.running = False
            self.changed.notify_all()
        if error:
            raise error
        return cast(T, result)

    def describe(self, stage: Stage) -> StageDescription:
        def work() -> StageDescription:
            self.described.append(stage.name)
            function = self.functions[stage.name]
            if isinstance(function, LyraError):  # a target that can't even be loaded
                raise function
            bound = {target: canonical for canonical, target in stage.input.items()}
            description = StageDescription(doc=function.__doc__)
            for param in inspect.signature(function).parameters.values():
                if param.kind is param.VAR_KEYWORD:
                    description.accepts_extra = True
                    continue
                required = param.default is param.empty
                default = None if required else param.default
                description.params.append(
                    Param(name=param.name, required=required, default=default, bound_to=bound.get(param.name))
                )
            return description

        return self._request(work)

    def call(
        self, stage: Stage, input: dict[str, Any], args: dict[str, Any], mapping: Mapping, detect: bool
    ) -> StageOutput:
        def work() -> StageOutput:
            sent = {**{stage.input[name]: value for name, value in input.items()}, **args}
            function = self.functions[stage.name]
            if isinstance(function, LyraError):
                raise function
            try:
                inspect.signature(function).bind(**sent)
            except TypeError as error:
                raise ContractError(str(error)) from error
            self.calls.append((stage.name, sent))
            self.detected.append(detect)
            result = function(**sent)
            where, warnings = mapping.model_dump(), []
            try:
                if detect:
                    where, warnings = shape.detect(stage.kind, result, where)
                data, more = shape.apply(stage.kind, result, where)
            except shape.ShapeMismatch as error:
                raise ShapeError(str(error), error.field, error.path, error.found) from error
            return StageOutput(**data, mapping=Mapping(**where), seconds=0.5, cold=True, warnings=warnings + more)

        return self._request(work)

    def state(self) -> Literal["stopped", "running", "busy"]:
        return "busy" if self.busy else "running" if self.running else "stopped"

    def worker_id(self) -> int | None:
        return self.starts if self.running else None

    def stop(self) -> bool:
        self.stops += 1
        self.stopping()
        with self.changed:
            was, self.running, self.ended = self.running, False, True
            self.changed.notify_all()
        return was


class FakeService(Fake):
    """An HTTP service: always there, and not Lyra's to stop."""

    def state(self) -> Literal["stopped", "running", "busy"]:
        return "running"

    def worker_id(self) -> int | None:
        return 0

    def stop(self) -> bool:
        self.stops += 1
        return False


class Fakes:
    """The factory. `functions` is the target's code, or an error where it can't be loaded; `made` every connector
    the engine asked for, in order."""

    def __init__(self, kind: type[Fake] = Fake, **functions: Any) -> None:
        self.kind = kind
        self.functions: dict[str, Any] = {
            "retrieve": retrieve,
            "rerank": rerank,
            "generate": generate,
            "evaluate": evaluate,
            **functions,
        }
        self.made: list[Fake] = []

    def __call__(self, manifest: Manifest) -> Fake:
        self.made.append(self.kind(manifest, self.functions))
        return self.made[-1]

    @property
    def calls(self) -> list[tuple[str, dict[str, Any]]]:
        return [call for fake in self.made for call in fake.calls]


@pytest.fixture
def home(tmp_path: Path) -> Path:
    return make_home(tmp_path)


def test_a_stage_runs_with_its_mapped_input_and_the_manifests_args(home: Path) -> None:
    fakes = Fakes()
    run = Engine(home, fakes).run_stage("toy", "retrieve", {"query": "Do cats purr?"})
    assert fakes.calls == [("retrieve", {"query_text": "Do cats purr?", "k": 3})]
    assert (run.run_id, run.project, run.stage, run.args) == ("r1", "toy", "retrieve", {"k": 3})
    assert run.output.documents == [Document(**found) for found in FOUND]
    assert run.output.mapping.documents == "0"


def test_a_run_says_how_many_documents_it_was_given(home: Path) -> None:
    engine = Engine(home, Fakes(rerank=lambda query, search_results: []))
    run = engine.run_pipeline("toy", "full", {"query": "x", "reference": "y"})
    assert [(step.stage, step.documents_in) for step in run.steps] == [
        ("retrieve", None),
        ("rerank", 2),  # and none out: this is the step that dropped them
        ("generate", 0),
        ("evaluate", 0),
    ]
    assert engine.run_stage("toy", "generate", {"query": "x"}).documents_in is None  # it takes some, and got none


CAT = {"id": "cat", "content": "Cats purr."}


@pytest.mark.parametrize(
    ("stage", "input", "expected"),
    [
        ("retrieve", {"q": "x"}, ["unknown input `q`", "`query` is missing", "takes query (text, required)"]),
        ("retrieve", {"query": 3}, ["`query` must be text, not int"]),
        ("retrieve", {"query": "x", "documents": [CAT]}, ["unknown input `documents`"]),
        ("rerank", {}, ["`query` is missing", "`documents` is missing"]),
        ("rerank", {"query": None, "documents": "Cats"}, ["`query` must be text", "`documents` must be a list"]),
        ("rerank", {"query": "x", "documents": [CAT, "Cats", {"id": 1}]}, ["documents[1]", "documents[2].content"]),
        ("rerank", {"query": "x", "documents": [{**CAT, "truncated": True}]}, ["documents[0].truncated"]),
        ("rerank", {"query": "x", "documents": ["Cats"] * 40}, ["documents[4]", "and 35 more"]),
        ("evaluate", {"answer": "a", "query": "x"}, ["`query` can't be given: the manifest doesn't map it"]),
    ],
)
def test_wrong_input_is_refused_before_a_worker_starts(
    home: Path, stage: str, input: dict[str, Any], expected: list[str]
) -> None:
    fakes = Fakes()
    with pytest.raises(InputError) as caught:
        Engine(home, fakes).run_stage("toy", stage, input)
    assert all(part in str(caught.value) for part in [f"toy.{stage}", *expected]), str(caught.value)
    assert fakes.made == []


def test_documents_reach_the_target_with_exactly_the_canonical_keys(home: Path) -> None:
    fakes = Fakes()
    Engine(home, fakes).run_stage("toy", "rerank", {"query": "x", "documents": [CAT]})
    sent = [{"id": "cat", "content": "Cats purr.", "score": None, "metadata": {}}]
    assert fakes.calls == [("rerank", {"query": "x", "search_results": sent})]


@pytest.mark.parametrize(
    ("project", "stage", "message"),
    [
        ("toi", "retrieve", "unknown project 'toi'. Known: toy"),
        ("../projects/toy", "retrieve", "unknown project"),
        ("toy", "retreive", "unknown stage 'retreive'. Known: retrieve, rerank, generate, evaluate"),
    ],
)
def test_unknown_names_list_the_known_ones(home: Path, project: str, stage: str, message: str) -> None:
    fakes = Fakes()
    with pytest.raises(NotFoundError, match=message.replace(".", r"\.")):
        Engine(home, fakes).run_stage(project, stage, {"query": "x"})
    assert fakes.made == []


def test_args_for_one_run_are_gone_in_the_next(home: Path) -> None:
    def forgetful(query_text: str, k: int = 3, where: Any = None) -> Any:
        where["seen"].append(query_text)  # a target that changes what it was given
        return FOUND

    manifest = home / "projects" / "toy.toml"
    manifest.write_text(manifest.read_text("utf-8").replace("{ k = 3 }", "{ k = 3, where = { seen = [] } }"), "utf-8")
    fakes = Fakes(retrieve=forgetful)
    engine = Engine(home, fakes)
    run = engine.run_stage("toy", "retrieve", {"query": "x"}, {"k": 9})
    assert run.args["k"] == 9
    assert engine.run_stage("toy", "retrieve", {"query": "x"}).args["k"] == 3
    assert [call[1]["k"] for call in fakes.calls] == [9, 3]
    assert fakes.calls[1][1]["where"] == {"seen": ["x"]}


def test_an_arg_that_the_input_already_fills_is_refused(home: Path) -> None:
    fakes = Fakes()
    with pytest.raises(InputError, match="`search_results` of rerank is already filled by the input `documents`"):
        Engine(home, fakes).run_stage("toy", "rerank", {"query": "x", "documents": [CAT]}, {"search_results": []})
    assert fakes.made == []


def test_an_evaluate_stage_without_a_reference_is_the_targets_to_judge_until_it_is_checked(home: Path) -> None:
    with pytest.raises(ContractError, match="reference"):
        Engine(home, Fakes()).run_stage("toy", "evaluate", {"answer": "x"})


INPUTS: dict[str, dict[str, Any]] = {
    "retrieve": {"query": "x"},
    "rerank": {"query": "x", "documents": FOUND},
    "generate": {"query": "x", "documents": FOUND},
    "evaluate": {"answer": "x", "reference": "y", "documents": FOUND},
}


def check(home: Path, *stages: str, **functions: Callable[..., Any]) -> None:
    """What `lyra check` does, in another engine as it is in another process."""
    engine = Engine(home, Fakes(**functions))
    for stage in stages or INPUTS:
        view = engine.describe("toy", stage, live=True)
        run = engine.run_stage("toy", stage, INPUTS[stage], use_lock=False)
        engine.record_check("toy", stage, view.description, run)


def test_until_a_stage_is_checked_its_shape_is_detected_with_a_warning(home: Path) -> None:
    fakes = Fakes()
    engine = Engine(home, fakes)
    run = engine.run_stage("toy", "retrieve", {"query": "x"})
    assert engine.describe("toy", "retrieve").status == "unchecked"
    assert fakes.made[0].detected == [True]
    assert any("lyra check toy" in warning for warning in run.warnings)


def test_a_checked_stage_runs_with_the_locked_mapping_and_says_nothing(home: Path) -> None:
    check(home)
    fakes = Fakes()
    run = Engine(home, fakes).run_stage("toy", "retrieve", {"query": "x"})
    assert fakes.made[0].detected == [False]
    assert run.warnings == []
    assert run.output.documents == [Document(**found) for found in FOUND]


def test_sources_that_were_empty_at_the_check_are_read_in_full_later(home: Path) -> None:
    """The lock knows where the list is, and not where its documents keep their fields."""
    sources: list[dict[str, Any]] = []

    def answer(**_: Any) -> dict[str, Any]:
        return {"answer": "Cats purr.", "sources": sources}

    check(home, "generate", generate=answer)
    sources.append({"text": "Cats purr when happy.", "doc_id": "cat", "score": 0.5, "metadata": {"page": 1}})

    run = Engine(home, Fakes(generate=answer)).run_stage("toy", "generate", INPUTS["generate"])

    assert run.output.documents
    (source,) = run.output.documents
    assert source == Document(id="cat", content="Cats purr when happy.", score=0.5, metadata={"page": 1})


def test_describe_answers_from_the_lock_without_a_worker_unless_asked_for_live(home: Path) -> None:
    check(home)
    fakes = Fakes()
    engine = Engine(home, fakes)
    view = engine.describe("toy", "retrieve")
    assert fakes.made == []
    assert (view.status, view.live, view.config.args) == ("checked", False, {"k": 3})
    assert view.checked_at is not None
    assert [param.name for param in view.tunable] == ["k", "formatted"]
    assert view.description.doc == "Finds what fits."
    fakes.functions["retrieve"] = lambda query_text, limit=3: FOUND
    live = engine.describe("toy", "retrieve", live=True)
    assert live.live and [param.name for param in live.tunable] == ["limit"]
    assert live.description.doc is None


def test_the_lock_records_the_check_and_nothing_the_target_said(home: Path) -> None:
    check(home, "retrieve")
    text = (home / "locks" / "toy.json").read_text(encoding="utf-8")
    entry = read_lock(home / "locks" / "toy.json")["retrieve"]
    assert (entry.args, entry.sample.seconds, entry.sample.documents) == ({"k": 3}, 0.5, 2)
    assert [param.name for param in entry.params] == ["query_text", "k", "formatted"]
    assert entry.target_commit  # the toy lives in this repo
    assert abs((datetime.now(UTC) - entry.checked_at).total_seconds()) < 60
    assert "Cats" not in text


def test_a_lock_makes_an_input_required_that_the_target_requires(home: Path) -> None:
    check(home, "evaluate")
    fakes = Fakes()
    engine = Engine(home, fakes)
    with pytest.raises(InputError, match=r"`reference` is missing.*reference \(text, required\)"):
        engine.run_stage("toy", "evaluate", {"answer": "x"})
    assert fakes.made == []


def test_an_unknown_arg_is_refused_without_a_call_once_a_live_look_confirms_it(home: Path) -> None:
    check(home, "retrieve")
    fakes = Fakes()
    engine = Engine(home, fakes)
    with pytest.raises(ContractError, match=r"toy\.retrieve has no parameter `kk`.*query_text, k, formatted"):
        engine.run_stage("toy", "retrieve", {"query": "x"}, {"kk": 9})
    assert fakes.made[0].described == ["retrieve"] and fakes.calls == []


def test_an_arg_the_target_has_gained_since_the_check_is_passed(home: Path) -> None:
    check(home, "retrieve")
    fakes = Fakes(retrieve=lambda query_text, k=3, formatted=False, boost=1: (FOUND, 0.1))
    run = Engine(home, fakes).run_stage("toy", "retrieve", {"query": "x"}, {"boost": 2})
    assert fakes.calls[0][1]["boost"] == 2
    assert any("`boost` is new" in warning for warning in run.warnings)


def test_a_function_that_takes_any_argument_judges_them_itself(home: Path) -> None:
    def anything(query_text: str, **options: Any) -> Any:
        return FOUND

    check(home, "retrieve", retrieve=anything)
    fakes = Fakes(retrieve=anything)
    Engine(home, fakes).run_stage("toy", "retrieve", {"query": "x"}, {"whatever": 1})
    assert fakes.calls == [("retrieve", {"query_text": "x", "k": 3, "whatever": 1})]


def lost_formatted(query_text: str, k: int = 3) -> Any:
    return (FOUND[:k], {"total": 0.01})


def test_a_parameter_that_is_gone_is_a_warning_until_a_call_passes_it(home: Path) -> None:
    """D9."""
    check(home, "retrieve")
    fakes = Fakes(retrieve=lost_formatted)
    engine = Engine(home, fakes)
    today = f"{datetime.now(UTC):%Y-%m-%d}"
    for _ in range(2):
        (warning,) = engine.run_stage("toy", "retrieve", {"query": "x"}).warnings
        assert "`formatted` is gone" in warning and today in warning
    calls = len(fakes.calls)
    with pytest.raises(ContractError, match=rf"no longer has `formatted`.*{today}.*It accepts: query_text, k"):
        engine.run_stage("toy", "retrieve", {"query": "x"}, {"formatted": True})
    assert len(fakes.calls) == calls


def test_a_renamed_input_parameter_is_named(home: Path) -> None:
    check(home, "retrieve")
    fakes = Fakes(retrieve=lambda text, k=3: FOUND)
    with pytest.raises(ContractError, match="no longer has `query_text`"):
        Engine(home, fakes).run_stage("toy", "retrieve", {"query": "x"})
    assert fakes.calls == []


@pytest.mark.parametrize("error", [WorkerError("died"), StageTimeout(0, 60)], ids=["crash", "timeout"])
def test_the_signature_is_compared_once_per_worker_process(home: Path, error: LyraError) -> None:
    check(home, "retrieve")
    fakes = Fakes(generate=error)
    engine = Engine(home, fakes)
    for _ in range(3):
        engine.run_stage("toy", "retrieve", {"query": "x"})
    (fake,) = fakes.made
    assert fake.described == ["retrieve"]
    with pytest.raises(type(error)):  # it takes the worker with it
        engine.run_stage("toy", "generate", {"query": "x"})
    fakes.functions["retrieve"] = lost_formatted
    run = engine.run_stage("toy", "retrieve", {"query": "x"})
    assert fake.described == ["retrieve", "retrieve"] and fake.starts == 2
    assert any("`formatted` is gone" in warning for warning in run.warnings)


def test_a_lock_written_by_another_engine_is_used_on_the_next_run(home: Path) -> None:
    fakes = Fakes()
    engine = Engine(home, fakes)
    assert engine.run_stage("toy", "retrieve", {"query": "x"}).warnings
    check(home, "retrieve")
    assert engine.run_stage("toy", "retrieve", {"query": "x"}).warnings == []
    assert fakes.made[0].detected == [True, False]


def test_a_lock_that_no_longer_fits_is_bypassed_and_repaired(home: Path) -> None:
    check(home, "retrieve")

    def reshaped(query_text: str, k: int = 3, formatted: bool = False) -> Any:
        return {"hits": FOUND}

    engine = Engine(home, Fakes(retrieve=reshaped))
    with pytest.raises(ShapeError, match="lyra check toy"):
        engine.run_stage("toy", "retrieve", {"query": "x"})
    run = engine.run_stage("toy", "retrieve", {"query": "x"}, use_lock=False)
    assert run.output.mapping.documents == "hits"
    assert any("lyra check toy" in warning for warning in run.warnings)
    engine.record_check("toy", "retrieve", engine.describe("toy", "retrieve", live=True).description, run)
    assert engine.run_stage("toy", "retrieve", {"query": "x"}).warnings == []


def test_a_wrong_shape_names_the_args_that_differ_from_the_check(home: Path) -> None:
    def retriever(query_text: str, k: int = 3, formatted: bool = False) -> Any:
        return "Cats purr." if formatted else (FOUND, 0.1)

    check(home, "retrieve", retrieve=retriever)
    engine = Engine(home, Fakes(retrieve=retriever))
    with pytest.raises(ShapeError) as caught:
        engine.run_stage("toy", "retrieve", {"query": "x"}, {"formatted": True})
    text = str(caught.value)
    assert "Cats purr." in text and "`formatted`: True, not set at the check" in text and "`k`" not in text
    assert caught.value.field == "documents"
    with pytest.raises(ShapeError, match="`k`: 9, 3 at the check"):
        engine.run_stage("toy", "retrieve", {"query": "x"}, {"formatted": True, "k": 9})


@pytest.mark.parametrize("live", [retrieve, lost_formatted])
def test_compare_tells_the_differences_from_the_lock_in_words(home: Path, live: Callable[..., Any]) -> None:
    engine = Engine(home, Fakes(retrieve=live))
    description = engine.describe("toy", "retrieve", live=True).description
    assert engine.compare("toy", "retrieve", description) is None  # it has never been checked
    check(home, "retrieve")
    expected = [] if live is retrieve else ["`formatted` is gone"]
    assert engine.compare("toy", "retrieve", description) == expected


def test_a_lock_that_cannot_be_read_counts_as_unchecked_with_a_warning(home: Path) -> None:
    check(home)
    (home / "locks" / "toy.json").write_text("{", encoding="utf-8")
    fakes = Fakes()
    engine = Engine(home, fakes)
    run = engine.run_stage("toy", "retrieve", {"query": "x"})
    view = engine.describe("toy", "retrieve")
    assert fakes.made[0].detected == [True]
    assert any("toy.json" in warning for warning in run.warnings)
    assert view.status == "unchecked" and any("toy.json" in warning for warning in view.warnings)


def test_an_output_added_to_the_manifest_wins_over_an_older_check(home: Path) -> None:
    check(home, "retrieve")
    edit(home / "projects" / "toy.toml", "args = { k = 3 }", 'args = { k = 3 }\noutput = { content = "id" }')
    engine = Engine(home, Fakes())
    assert engine.describe("toy", "retrieve").status == "stale"
    for _ in range(2):  # without a lock that fits, then with one
        run = engine.run_stage("toy", "retrieve", {"query": "x"})
        assert run.output.documents and [found.content for found in run.output.documents] == ["cat", "dog"]
        check(home, "retrieve")
    assert engine.describe("toy", "retrieve").status == "checked"


def edit(path: Path, old: str, new: str) -> None:
    """Change a file the way a person does: later than the last time it was written."""
    text, before = path.read_text(encoding="utf-8"), path.stat().st_mtime_ns
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")
    os.utime(path, ns=(before + 10**9, before + 10**9))


def until(true: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 10
    while not true():
        assert time.monotonic() < deadline
        time.sleep(0.005)


class Gate:
    """A target function that says when it has started and ends when it is let go."""

    def __init__(self, result: Any = (FOUND, 0.1)) -> None:
        self.started, self.go, self.result = threading.Event(), threading.Event(), result

    def __call__(self, query_text: str, k: int = 3, formatted: bool = False) -> Any:
        self.started.set()
        assert self.go.wait(10)
        return self.result


def in_thread(work: Callable[[], Any]) -> Callable[[], Any]:
    """Start the work elsewhere. The returned function waits for it and gives its result, or what it raised."""
    outcome: list[Any] = []

    def run() -> None:
        try:
            outcome.append(work())
        except LyraError as error:
            outcome.append(error)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()

    def join() -> Any:
        thread.join(10)
        assert not thread.is_alive()
        return outcome[0]

    return join


def test_edited_args_apply_to_the_next_run_and_keep_the_worker(home: Path) -> None:
    check(home, "retrieve")
    fakes = Fakes()
    engine = Engine(home, fakes)
    engine.run_stage("toy", "retrieve", {"query": "x"})
    edit(home / "projects" / "toy.toml", "{ k = 3 }", "{ k = 1 }")
    run = engine.run_stage("toy", "retrieve", {"query": "x"})
    assert run.args == {"k": 1} and run.output.documents and len(run.output.documents) == 1
    assert run.warnings == []  # tuning doesn't make a check stale
    assert len(fakes.made) == 1 and fakes.made[0].stops == 0


def test_an_edited_hooks_file_stops_the_worker_once_after_its_call(home: Path) -> None:
    check(home)
    gate = Gate()
    fakes = Fakes(retrieve=gate)
    engine = Engine(home, fakes)
    running = in_thread(lambda: engine.run_stage("toy", "retrieve", {"query": "x"}))
    assert gate.started.wait(10)
    edit(home / "projects" / "toy_hooks.py", 'model="toy-1"', 'model="toy-2"')
    assert engine.describe("toy", "retrieve").status == "checked"  # it calls no hook
    run = engine.run_stage("toy", "generate", {"query": "x"})
    assert any("changed" in warning for warning in run.warnings)
    old, new = fakes.made
    assert old.stops == 0 and new.running
    gate.go.set()
    assert running().output.documents
    assert (old.stops, old.running, new.stops) == (1, False, 0)


def test_a_touched_hooks_file_stops_nothing(home: Path) -> None:
    fakes = Fakes()
    engine = Engine(home, fakes)
    engine.run_stage("toy", "generate", {"query": "x"})
    edit(home / "projects" / "toy_hooks.py", "import", "import")
    engine.run_stage("toy", "generate", {"query": "x"})
    assert len(fakes.made) == 1 and fakes.made[0].stops == 0


@pytest.mark.parametrize("key", ["python", "root", "hooks", "env", "idle_timeout_s"])
def test_an_edit_of_what_a_worker_starts_from_replaces_it(home: Path, tmp_path: Path, key: str) -> None:
    path = home / "projects" / "toy.toml"
    (tmp_path / "python.exe").touch()
    (home / "projects" / "other_hooks.py").write_bytes((home / "projects" / "toy_hooks.py").read_bytes())
    before = load_manifest(path)
    assert before.root and before.python
    old, new = {
        "python": (before.python.as_posix(), (tmp_path / "python.exe").as_posix()),
        "root": (f"root = '{before.root.as_posix()}'", f"root = '{tmp_path.as_posix()}'"),
        "hooks": ("toy_hooks.py", "other_hooks.py"),
        "env": ("env = { ", "env = { MODE = 'other', "),
        "idle_timeout_s": ("schema = 1", "schema = 1\nidle_timeout_s = 5"),
    }[key]
    fakes = Fakes()
    engine = Engine(home, fakes)
    engine.run_stage("toy", "retrieve", {"query": "x"})
    edit(path, old, new)
    engine.run_stage("toy", "retrieve", {"query": "x"})
    assert [(fake.running, fake.stops) for fake in fakes.made] == [(False, 1), (True, 0)]
    assert getattr(fakes.made[1].manifest, key) != getattr(before, key)


@pytest.mark.parametrize(
    ("retrieve", "input"),
    [
        (retrieve, {"q": "x"}),
        (StageFailed("import", "ImportError", "no torch"), {"query": "x"}),
        (lambda query_text: FOUND, {"query": "x"}),
        (lambda query_text, k: 5, {"query": "x"}),
    ],
    ids=["wrong-input", "cannot-be-loaded", "contract", "shape"],
)
def test_a_run_that_raised_no_longer_holds_its_worker(home: Path, retrieve: Any, input: dict[str, Any]) -> None:
    check(home, "retrieve")
    fakes = Fakes(retrieve=retrieve)
    engine = Engine(home, fakes)
    engine.run_stage("toy", "generate", {"query": "x"})
    with pytest.raises(LyraError):
        engine.run_stage("toy", "retrieve", input)
    edit(home / "projects" / "toy.toml", "env = { ", "env = { MODE = 'other', ")
    engine.run_stage("toy", "generate", {"query": "x"})
    assert [(fake.running, fake.stops) for fake in fakes.made] == [(False, 1), (True, 0)]


def test_a_manifest_that_breaks_is_reported_and_leaves_the_worker_alone(home: Path) -> None:
    """An editor saves in steps, so a call can see half a file."""
    path = home / "projects" / "toy.toml"
    fakes = Fakes()
    engine = Engine(home, fakes)
    engine.run_stage("toy", "retrieve", {"query": "x"})
    whole = path.read_text(encoding="utf-8")
    edit(path, whole, whole[: len(whole) // 2])
    for _ in range(2):
        with pytest.raises(ManifestError):
            engine.run_stage("toy", "retrieve", {"query": "x"})
    (status,) = engine.projects()
    assert status.problems and status.state == "running"
    edit(path, whole[: len(whole) // 2], whole.replace("{ k = 3 }", "{ k = 1 }"))
    assert engine.run_stage("toy", "retrieve", {"query": "x"}).args == {"k": 1}
    assert len(fakes.made) == 1 and (fakes.made[0].starts, fakes.made[0].stops) == (1, 0)


def test_a_broken_manifest_that_comes_back_with_another_environment_replaces_the_worker(home: Path) -> None:
    path = home / "projects" / "toy.toml"
    fakes = Fakes()
    engine = Engine(home, fakes)
    engine.run_stage("toy", "retrieve", {"query": "x"})
    edit(path, "schema = 1", "schema = 1\ncolour = 2")
    with pytest.raises(ManifestError, match="colour"):
        engine.run_stage("toy", "retrieve", {"query": "x"})
    edit(path, "colour = 2", "idle_timeout_s = 5")
    engine.run_stage("toy", "retrieve", {"query": "x"})
    assert [(fake.running, fake.stops) for fake in fakes.made] == [(False, 1), (True, 0)]


def test_a_manifest_mended_from_outside_is_read_again(home: Path) -> None:
    """The file itself stays as it is: what was missing appears beside it."""
    hooks = home / "projects" / "toy_hooks.py"
    hooks.rename(hooks.with_suffix(".away"))
    engine = Engine(home, Fakes())
    with pytest.raises(ManifestError, match="toy_hooks.py"):
        engine.run_stage("toy", "retrieve", {"query": "x"})
    hooks.with_suffix(".away").rename(hooks)
    assert engine.run_stage("toy", "retrieve", {"query": "x"}).output.documents


def test_a_hooks_file_that_cannot_be_read_for_a_moment_leaves_the_worker_alone(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As while an editor or a virus scanner holds it."""
    fakes, hooks, read = Fakes(), home / "projects" / "toy_hooks.py", Path.read_bytes
    engine = Engine(home, fakes)
    engine.run_stage("toy", "generate", {"query": "x"})
    edit(hooks, "import", "import")

    def refused(path: Path) -> bytes:
        if path == hooks:
            raise PermissionError("in use")
        return read(path)

    with monkeypatch.context() as held:
        held.setattr(Path, "read_bytes", refused)
        with pytest.raises(ManifestError, match="hooks: can't be read: in use"):
            engine.run_stage("toy", "generate", {"query": "x"})
    engine.run_stage("toy", "generate", {"query": "x"})
    assert len(fakes.made) == 1 and (fakes.made[0].starts, fakes.made[0].stops) == (1, 0)


def test_a_deleted_manifest_stops_its_worker(home: Path) -> None:
    fakes = Fakes()
    engine = Engine(home, fakes)
    engine.run_stage("toy", "retrieve", {"query": "x"})
    (home / "projects" / "toy.toml").unlink()
    with pytest.raises(NotFoundError, match="Known: none"):
        engine.run_stage("toy", "retrieve", {"query": "x"})
    assert fakes.made[0].stops == 1


def test_documents_from_feeds_an_earlier_runs_full_documents(home: Path) -> None:
    fakes = Fakes()
    engine = Engine(home, fakes)
    first = engine.run_stage("toy", "retrieve", {"query": "x"})
    assert first.output.documents
    first.output.documents[0].content = "cut..."  # what a caller does to its copy
    first.output.documents[0].metadata.clear()
    engine.run_stage("toy", "rerank", {"query": "x"}, documents_from=first.run_id)
    assert fakes.calls[1] == ("rerank", {"query": "x", "search_results": FOUND})


def test_documents_from_that_cannot_work_is_refused_without_a_call(home: Path) -> None:
    fakes = Fakes()
    engine = Engine(home, fakes)
    engine.run_stage("toy", "retrieve", {"query": "x"})
    engine.run_stage("toy", "evaluate", {"answer": "x", "reference": "y"})
    calls = len(fakes.calls)
    with pytest.raises(NotFoundError, match="unknown run 'r9'. Known: r1, r2"):
        engine.run_stage("toy", "rerank", {"query": "x"}, documents_from="r9")
    with pytest.raises(InputError, match="both"):
        engine.run_stage("toy", "rerank", {"query": "x", "documents": FOUND}, documents_from="r1")
    with pytest.raises(InputError, match=r"r2 \(toy\.evaluate\) returned no documents"):
        engine.run_stage("toy", "rerank", {"query": "x"}, documents_from="r2")
    with pytest.raises(InputError, match="unknown input `documents`"):
        engine.run_stage("toy", "retrieve", {"query": "x"}, documents_from="r1")
    assert len(fakes.calls) == calls


def test_the_last_twenty_runs_are_kept(home: Path) -> None:
    engine = Engine(home, Fakes())
    for _ in range(21):
        last = engine.run_stage("toy", "retrieve", {"query": "x"})
    assert last.run_id == "r21"
    with pytest.raises(NotFoundError, match=r"unknown run 'r1'\. Known: r2, r3, .*r21$"):
        engine.run_stage("toy", "rerank", {"query": "x"}, documents_from="r1")
    assert engine.run_stage("toy", "rerank", {"query": "x"}, documents_from="r2").run_id == "r22"


def test_a_pipeline_hands_each_result_on_and_keeps_previews_out(home: Path) -> None:
    """The generator returns 20 characters of each source; the evaluator gets the reranker's full documents."""
    fakes = Fakes()
    done = Engine(home, fakes).run_pipeline("toy", "full", {"query": "x", "reference": "y"})
    reranked = [{**found, "score": 1.0} for found in reversed(FOUND)]
    assert fakes.calls == [
        ("retrieve", {"query_text": "x", "k": 3}),
        ("rerank", {"query": "x", "search_results": FOUND}),
        ("generate", {"query": "x", "documents": reranked}),
        ("evaluate", {"answer": "They purr.", "reference": "y", "contexts": reranked}),
    ]
    assert (done.project, done.pipeline, done.status, done.failed_step, done.error) == ("toy", "full", "ok", None, None)
    assert [(run.stage, run.run_id) for run in done.steps] == [
        ("retrieve", "r1"),
        ("rerank", "r2"),
        ("generate", "r3"),
        ("evaluate", "r4"),
    ]
    previews = done.steps[2].output.documents
    assert previews and all(len(preview.content) == 20 for preview in previews)
    assert done.steps[3].output.scores == {"overlap": 0.5, "context_chars": sum(len(d["content"]) for d in FOUND)}


def test_pipeline_args_go_to_their_step_for_that_run(home: Path) -> None:
    fakes = Fakes()
    engine = Engine(home, fakes)
    done = engine.run_pipeline("toy", "query", {"query": "x"}, {"retrieve": {"k": 1}, "rerank": {"top_k": 7}})
    assert [run.args for run in done.steps] == [{"k": 1}, {"top_k": 7}]
    assert [run.args for run in engine.run_pipeline("toy", "query", {"query": "x"}).steps] == [{"k": 3}, {}]


def test_a_failed_step_keeps_what_was_finished(home: Path) -> None:
    """D7."""

    def broken(query: str, search_results: Any) -> Any:
        raise StageFailed("call", "RuntimeError", "CUDA out of memory", "File rerank.py, line 8")

    fakes = Fakes(rerank=broken)
    engine = Engine(home, fakes)
    failed = engine.run_pipeline("toy", "full", {"query": "x"})
    assert (failed.status, failed.failed_step) == ("failed", "rerank")
    assert failed.error and failed.error.type == "StageFailed"
    assert "CUDA out of memory" in failed.error.text and "line 8" in failed.error.text
    (first,) = failed.steps
    assert first.output.documents == [Document(**found) for found in FOUND]
    fakes.functions["rerank"] = rerank
    engine.run_stage("toy", "rerank", {"query": "x"}, documents_from=first.run_id)
    assert fakes.calls[-1] == ("rerank", {"query": "x", "search_results": FOUND})


@pytest.mark.parametrize(
    "error",
    [
        ContractError("missing `x`"),
        ShapeError("no documents"),
        StageTimeout(0, 60),
        WorkerError("died", "Killed"),
        InputError("ORION_TOKEN isn't set"),
    ],
    ids=lambda error: type(error).__name__,
)
def test_every_way_a_connector_fails_ends_a_pipeline_and_is_raised_by_a_stage(home: Path, error: LyraError) -> None:
    def failing(query: str, search_results: Any) -> Any:
        raise error

    engine = Engine(home, Fakes(rerank=failing))
    failed = engine.run_pipeline("toy", "query", {"query": "x"})
    assert failed.error and (failed.error.type, failed.error.text) == (type(error).__name__, str(error))
    assert failed.error.raised is error  # for a caller that wants to raise it after all
    with pytest.raises(type(error)):
        engine.run_stage("toy", "rerank", {"query": "x", "documents": FOUND})


@pytest.mark.parametrize(
    ("input", "args", "expected"),
    [
        ({}, {}, ["toy.full", "`query` is missing", "reference (text, required)"]),
        ({"query": "x"}, {}, ["`reference` is missing"]),
        ({"query": 5, "reference": "y"}, {}, ["`query` must be text"]),
        ({"query": "x", "reference": "y", "documents": []}, {}, ["`documents` can't be given: an earlier step"]),
        ({"query": "x", "reference": "y"}, {"k": 5}, ["`k` isn't a step", "retrieve, rerank, generate, evaluate"]),
        ({"query": "x", "reference": "y"}, {"rerank": 5}, ["args of `rerank`"]),
        (
            {"query": "x", "reference": "y"},
            {"rerank": {"query": "z"}},
            ["`query` of rerank is already filled by the input"],
        ),
        ({"q": "x"}, {"rerank": {"kk": 1}, "evaluate": {"jj": 1}}, ["`q`", "`reference` is missing", "`kk`", "`jj`"]),
    ],
)
def test_what_is_wrong_with_any_step_is_said_before_the_first(
    home: Path, input: dict[str, Any], args: dict[str, Any], expected: list[str]
) -> None:
    """D6."""
    check(home)
    fakes = Fakes()
    with pytest.raises(InputError) as caught:
        Engine(home, fakes).run_pipeline("toy", "full", input, args)
    assert all(part in str(caught.value) for part in expected), str(caught.value)
    assert fakes.made == []


def test_unknown_args_of_every_step_are_refused_before_the_first(home: Path) -> None:
    check(home)
    fakes = Fakes()
    engine = Engine(home, fakes)
    given = {"query": "x", "reference": "y"}
    with pytest.raises(ContractError) as caught:
        engine.run_pipeline("toy", "full", given, {"rerank": {"kk": 1}, "generate": {"jj": 1}})
    assert all(part in str(caught.value) for part in ["toy.rerank", "`kk`", "top_k", "toy.generate", "`jj`", "style"])
    with pytest.raises(ContractError) as caught:
        engine.run_pipeline("toy", "full", given, {"rerank": {"kk": 1}})
    assert [param.name for param in caught.value.params] == ["query", "search_results", "top_k"]
    assert fakes.calls == [] and engine.run_pipeline("toy", "full", given).steps[0].run_id == "r1"


def test_an_unknown_pipeline_lists_the_known_ones(home: Path) -> None:
    fakes = Fakes()
    with pytest.raises(NotFoundError, match="unknown pipeline 'ful'. Known: query, full"):
        Engine(home, fakes).run_pipeline("toy", "ful", {"query": "x"})
    assert fakes.made == []


API = """
[stages.api]
kind = "retrieve"
url = "http://127.0.0.1:1/query"
input = { query = "query" }
headers = { Authorization = "Bearer ${TOKEN}" }
"""


def add_project(home: Path, name: str, extra: str = "", keep: bool = True) -> None:
    """A second project: a copy of toy, or with `keep=False` only what is in `extra`."""
    text = (home / "projects" / "toy.toml").read_text(encoding="utf-8") if keep else 'schema = 1\nname = "toy"\n'
    (home / "projects" / f"{name}.toml").write_text(text.replace('"toy"', f'"{name}"') + extra, encoding="utf-8")


def test_projects_lists_everything_there_is_without_starting_it(home: Path) -> None:
    check(home, "retrieve", "evaluate")
    add_project(home, "api", API, keep=False)
    (home / "projects" / "broken.toml").write_text("colour = 1", encoding="utf-8")
    fakes = Fakes()
    api, broken, toy = Engine(home, fakes).projects()
    assert fakes.made == []
    assert [status.name for status in (api, broken, toy)] == ["api", "broken", "toy"]
    assert api.state == "running" and api.locks == {"api": "unchecked"}  # nothing of Lyra's has to start
    assert broken.manifest is None and any("colour" in problem for problem in broken.problems)
    assert toy.manifest and toy.problems == [] and toy.state == "stopped"
    assert toy.locks == {"retrieve": "checked", "rerank": "unchecked", "generate": "unchecked", "evaluate": "checked"}
    assert toy.inputs == {"query": {"query": True}, "full": {"query": True, "reference": True}}


def test_projects_of_an_empty_or_missing_home(tmp_path: Path) -> None:
    assert Engine(tmp_path / "nowhere", Fakes()).projects() == []


def test_the_state_of_a_worker_is_seen_during_its_call(home: Path) -> None:
    gate = Gate()
    engine = Engine(home, Fakes(retrieve=gate))
    running = in_thread(lambda: engine.run_stage("toy", "retrieve", {"query": "x"}))
    assert gate.started.wait(10)
    assert [status.state for status in engine.projects()] == ["busy"]
    gate.go.set()
    running()
    assert [status.state for status in engine.projects()] == ["running"]


def test_a_problem_with_the_lock_file_is_a_warning_of_its_project(home: Path) -> None:
    check(home, "retrieve")
    (home / "locks" / "toy.json").write_text("{", encoding="utf-8")
    (toy,) = Engine(home, Fakes()).projects()
    assert toy.locks["retrieve"] == "unchecked" and any("toy.json" in warning for warning in toy.warnings)


def test_two_projects_run_at_the_same_time(home: Path) -> None:
    both = threading.Barrier(2, timeout=10)

    def meeting(query_text: str, k: int = 3) -> Any:
        both.wait()  # passes only if the other project's call is running too
        return FOUND

    add_project(home, "other")
    engine = Engine(home, Fakes(retrieve=meeting))
    first = in_thread(lambda: engine.run_stage("toy", "retrieve", {"query": "x"}))
    second = in_thread(lambda: engine.run_stage("other", "retrieve", {"query": "x"}))
    assert {first().run_id, second().run_id} == {"r1", "r2"}


def test_a_project_with_calls_and_urls_gets_a_connector_of_each_kind(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real classes are replaced; this shows only which one a stage gets."""
    python, http = Fakes(), Fakes(FakeService, api=lambda query: FOUND)
    monkeypatch.setattr("lyra.engine.PythonConnector", python)
    monkeypatch.setattr("lyra.engine.HttpConnector", http)
    add_project(home, "mixed", API)
    engine = Engine(home)
    engine.run_stage("mixed", "api", {"query": "x"})
    assert len(http.made) == 1 and python.made == []
    for stage in ("retrieve", "generate"):
        engine.run_stage("mixed", stage, {"query": "x"})
    assert [name for name, _ in python.calls] == ["retrieve", "generate"] and len(python.made) == len(http.made) == 1
    engine.close()
    assert python.made[0].stops == http.made[0].stops == 1


def test_stop_ends_the_worker_and_says_whether_there_was_one(home: Path) -> None:
    fakes = Fakes()
    engine = Engine(home, fakes)
    assert engine.stop("toy") is False
    engine.run_stage("toy", "retrieve", {"query": "x"})
    assert engine.stop("toy") is True and engine.stop("toy") is False
    assert not fakes.made[0].running
    assert engine.run_stage("toy", "retrieve", {"query": "x"}).run_id == "r2"  # it starts again when needed
    with pytest.raises(NotFoundError, match="unknown project 'toi'. Known: toy"):
        engine.stop("toi")


def test_stop_reaches_a_worker_whose_manifest_is_gone(home: Path) -> None:
    fakes = Fakes()
    engine = Engine(home, fakes)
    engine.run_stage("toy", "retrieve", {"query": "x"})
    (home / "projects" / "toy.toml").unlink()
    assert engine.stop("toy") is True


@pytest.mark.parametrize("end", [Engine.close, lambda engine: engine.stop("toy")], ids=["close", "stop"])
def test_a_running_and_a_waiting_call_both_end_when_the_worker_is_stopped(
    home: Path, end: Callable[[Engine], Any]
) -> None:
    gate = Gate()
    fakes = Fakes(retrieve=gate)
    engine = Engine(home, fakes)
    running = in_thread(lambda: engine.run_stage("toy", "retrieve", {"query": "x"}))
    assert gate.started.wait(10)
    waiting = in_thread(lambda: engine.run_stage("toy", "generate", {"query": "x"}))
    until(lambda: fakes.made[0].waiting == 1)
    began = time.monotonic()
    end(engine)
    assert isinstance(running(), WorkerError) and isinstance(waiting(), WorkerError)
    assert time.monotonic() - began < 2
    assert [(fake.starts, fake.running) for fake in fakes.made] == [(1, False)]
    assert [name for name, _ in fakes.calls] == ["retrieve"]


def test_a_stopped_project_starts_no_worker_for_a_later_step(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The first step is a service, which goes on; the second would be the first to need the worker."""
    gate = Gate()
    python, http = Fakes(), Fakes(FakeService, api=lambda query: gate(query))
    monkeypatch.setattr("lyra.engine.PythonConnector", python)
    monkeypatch.setattr("lyra.engine.HttpConnector", http)
    add_project(home, "mixed", API + '[pipelines.both]\nsteps = ["api", "rerank"]\n')
    engine = Engine(home)
    running = in_thread(lambda: engine.run_pipeline("mixed", "both", {"query": "x"}))
    assert gate.started.wait(10)
    assert engine.stop("mixed") is False
    gate.go.set()
    failed = running()
    assert (failed.status, failed.failed_step, failed.error.type) == ("failed", "rerank", "WorkerError")
    assert [run.stage for run in failed.steps] == ["api"] and python.made == []


def test_stop_reaches_a_replaced_worker_that_is_still_in_its_call(home: Path) -> None:
    gate = Gate()
    fakes = Fakes(retrieve=gate)
    engine = Engine(home, fakes)
    running = in_thread(lambda: engine.run_stage("toy", "retrieve", {"query": "x"}))
    assert gate.started.wait(10)
    edit(home / "projects" / "toy_hooks.py", 'model="toy-1"', 'model="toy-2"')
    engine.run_stage("toy", "generate", {"query": "x"})
    assert [fake.running for fake in fakes.made] == [True, True]
    assert engine.stop("toy") is True
    assert isinstance(running(), WorkerError)
    assert [fake.running for fake in fakes.made] == [False, False]


def test_close_stops_every_worker_at_the_same_time_and_for_good(home: Path) -> None:
    add_project(home, "other")
    fakes = Fakes()
    engine = Engine(home, fakes)
    for project in ("toy", "other"):
        engine.run_stage(project, "retrieve", {"query": "x"})
    both = threading.Barrier(2, timeout=10)
    for fake in fakes.made:
        fake.stopping = both.wait  # each stop waits until the other has begun
    engine.close()
    engine.close()
    assert [fake.running for fake in fakes.made] == [False, False]
    with pytest.raises(WorkerError, match="stopped"):
        engine.run_stage("toy", "retrieve", {"query": "x"})
    assert len(fakes.made) == 2


def test_an_ended_worker_is_forgotten(home: Path) -> None:
    fakes = Fakes()
    engine = Engine(home, fakes)
    engine.run_stage("toy", "generate", {"query": "x"})
    edit(home / "projects" / "toy_hooks.py", 'model="toy-1"', 'model="toy-2"')
    engine.run_stage("toy", "generate", {"query": "x"})
    engine.close()
    assert [fake.stops for fake in fakes.made] == [1, 1]


def test_close_does_not_wait_for_a_worker_that_will_not_stop(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("lyra.engine.CLOSE_WITHIN_S", 0.1)
    fakes = Fakes()
    engine = Engine(home, fakes)
    engine.run_stage("toy", "retrieve", {"query": "x"})
    never = threading.Event()
    fakes.made[0].stopping = lambda: never.wait(5)
    began = time.monotonic()
    engine.close()
    assert time.monotonic() - began < 2
    never.set()


def test_close_also_stops_a_worker_that_an_edit_has_replaced_during_its_call(home: Path) -> None:
    gate = Gate()
    fakes = Fakes(retrieve=gate)
    engine = Engine(home, fakes)
    running = in_thread(lambda: engine.run_stage("toy", "retrieve", {"query": "x"}))
    assert gate.started.wait(10)
    edit(home / "projects" / "toy_hooks.py", 'model="toy-1"', 'model="toy-2"')
    engine.run_stage("toy", "generate", {"query": "x"})
    engine.close()
    assert [fake.running for fake in fakes.made] == [False, False]
    assert isinstance(running(), WorkerError)


def test_a_hook_edited_while_it_is_checked_is_not_recorded_as_checked(home: Path) -> None:
    engine = Engine(home, Fakes())
    description = engine.describe("toy", "generate", live=True).description
    run = engine.run_stage("toy", "generate", {"query": "x"}, use_lock=False)
    edit(home / "projects" / "toy_hooks.py", 'model="toy-1"', 'model="toy-2"')
    engine.record_check("toy", "generate", description, run)
    assert engine.projects()[0].locks["generate"] == "stale"


def test_a_lock_that_could_not_be_opened_for_a_moment_is_read_again(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another process that is just replacing the file, on Windows."""

    def refuse(path: Path) -> Any:
        monkeypatch.undo()
        raise PermissionError(13, "Permission denied")

    check(home, "retrieve")
    engine = Engine(home, Fakes())
    monkeypatch.setattr("lyra.engine.read_lock", refuse)
    assert engine.projects()[0].locks["retrieve"] == "unchecked"
    assert engine.projects()[0].locks["retrieve"] == "checked"


def test_many_threads_on_one_project_share_its_worker(home: Path) -> None:
    fakes = Fakes()
    engine = Engine(home, fakes)
    runs = [in_thread(lambda: engine.run_stage("toy", "retrieve", {"query": "x"})) for _ in range(12)]
    assert {run().run_id for run in runs} == {f"r{number}" for number in range(1, 13)}
    assert len(fakes.made) == 1 and fakes.made[0].stops == 0


def test_what_the_engine_returns_can_be_changed_without_changing_a_later_run(home: Path) -> None:
    check(home, "retrieve")
    fakes = Fakes()
    engine = Engine(home, fakes)
    for live in (False, True):
        view = engine.describe("toy", "retrieve", live=live)
        view.config.args["k"] = 99
        view.description.params.clear()
        view = engine.describe("toy", "retrieve", live=live)
        view.description.params[0].required = False
        view.description.params[1].name = "changed"
    (status,) = engine.projects()
    assert status.manifest
    status.manifest.stages["retrieve"].args["k"] = 99
    status.manifest.pipelines["query"].steps.clear()
    with pytest.raises(ContractError) as caught:
        engine.run_stage("toy", "retrieve", {"query": "x"}, {"kk": 1})
    caught.value.params[1].name = "changed"
    run = engine.run_stage("toy", "retrieve", {"query": "x"})
    assert (run.args, run.warnings) == ({"k": 3}, [])
    assert [param.name for param in engine.describe("toy", "retrieve").description.params] == [
        "query_text",
        "k",
        "formatted",
    ]
    assert engine.run_pipeline("toy", "query", {"query": "x"}).status == "ok"


def test_a_relative_home_is_made_absolute(home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A worker gets the hooks path and runs in another folder."""
    monkeypatch.chdir(home.parent)
    fakes = Fakes()
    engine = Engine(Path(home.name), fakes)
    assert engine.home == home
    monkeypatch.chdir(home)
    engine.run_stage("toy", "generate", {"query": "x"})
    assert fakes.made[0].manifest.hooks == home / "projects" / "toy_hooks.py"


def test_a_run_without_the_lock_ignores_what_the_lock_requires(home: Path) -> None:
    check(home, "evaluate")
    engine = Engine(home, Fakes(evaluate=lambda answer, reference="", contexts=None: {"overlap": 0.5}))
    with pytest.raises(InputError, match="`reference` is missing"):
        engine.run_stage("toy", "evaluate", {"answer": "x"})
    run = engine.run_stage("toy", "evaluate", {"answer": "x"}, use_lock=False)
    assert run.output.scores == {"overlap": 0.5}


def test_a_later_step_that_cannot_be_loaded_keeps_what_was_finished(home: Path) -> None:
    check(home)
    engine = Engine(home, Fakes(rerank=StageFailed("import", "ImportError", "no torch")))
    failed = engine.run_pipeline("toy", "query", {"query": "x"})
    assert (failed.status, failed.failed_step) == ("failed", "rerank")
    assert [run.stage for run in failed.steps] == ["retrieve"]


# --- trials ---------------------------------------------------------------------------------------------------

QUESTION = {"query": "x"}
OTHER_ENV = Variant(env={"MODE": "other"})


def test_a_plan_says_what_would_run(home: Path) -> None:
    fakes = Fakes()
    with Engine(home, fakes).trial("toy") as trial:
        plain = trial.plan("full")
        assert (plain.pipeline, [stage.name for stage in plain.steps]) == (
            "full",
            ["retrieve", "rerank", "generate", "evaluate"],
        )
        assert plain.args == {"retrieve": {"k": 3}, "rerank": {}, "generate": {}, "evaluate": {}}
        assert plain.inputs == {"query": True, "reference": False}
        assert list(plain.env) == ["TOY_COUNTER"]
        wide = {"retrieve": {"formatted": False}, "rerank": {"top_k": 9}}
        changed = trial.plan("full", Variant(pipeline="query", args=wide, env={"MODE": "other"}))
        assert (changed.pipeline, [stage.name for stage in changed.steps]) == ("query", ["retrieve", "rerank"])
        assert changed.args == {"retrieve": {"k": 3, "formatted": False}, "rerank": {"top_k": 9}}
        assert changed.inputs == {"query": True}
        assert changed.env == {**plain.env, "MODE": "other"}
    assert fakes.made == []


@pytest.mark.parametrize(
    ("pipeline", "variant", "expected"),
    [
        ("ful", Variant(), ["unknown pipeline 'ful'. Known: query, full"]),
        ("full", Variant(pipeline="ful"), ["unknown pipeline 'ful'. Known: query, full"]),
        ("query", Variant(args={"generate": {"style": "x"}}), ["toy.query", "`generate` isn't a step"]),
        ("full", Variant(pipeline="query", args={"generate": {"style": "x"}}), ["`generate` isn't a step"]),
        ("query", Variant(args={"rerank": {"query": "x"}}), ["`query` of rerank is already filled by the input"]),
        (
            "query",
            Variant(args={"retrieve": {"kk": 1}, "rerank": {"jj": 1}}),
            ["retrieve had no parameter `kk` when checked (it takes k, formatted)", "`jj`", "top_k", "lyra check toy"],
        ),
    ],
)
def test_what_is_wrong_with_a_plan_is_said_without_a_process(
    home: Path, pipeline: str, variant: Variant, expected: list[str]
) -> None:
    check(home)
    fakes = Fakes()
    with Engine(home, fakes).trial("toy") as trial, pytest.raises(InputError) as caught:
        trial.plan(pipeline, variant)
    assert all(part in str(caught.value) for part in expected), str(caught.value)
    assert fakes.made == []


def test_what_only_the_live_function_can_tell_shows_at_the_first_run(home: Path) -> None:
    fakes = Fakes()
    with Engine(home, fakes).trial("toy") as trial:
        plan = trial.plan("query", Variant(args={"rerank": {"kk": 1}}))  # never checked, so nobody knows yet
        failed = trial.run(plan, QUESTION)
    assert (failed.status, failed.failed_step) == ("failed", "rerank")
    assert failed.error and isinstance(failed.error.raised, ContractError)


def test_a_trials_runs_are_like_others_and_arent_kept(home: Path) -> None:
    engine = Engine(home, Fakes())
    before = engine.run_pipeline("toy", "query", QUESTION)
    with engine.trial("toy") as trial:
        plan = trial.plan("query")
        for _ in range(30):
            run = trial.run(plan, QUESTION)
        with pytest.raises(InputError, match="`query` is missing"):
            trial.run(plan, {})
    assert [step.run_id for step in run.steps] == ["", ""]
    assert [step.output for step in run.steps] == [step.output for step in before.steps]
    after = engine.run_stage("toy", "rerank", QUESTION, documents_from=before.steps[0].run_id)
    assert after.run_id == "r3"


def test_a_trial_has_the_project_to_itself(home: Path) -> None:
    check(home, "retrieve")
    add_project(home, "mixed", API)
    add_project(home, "other")
    engine = Engine(home, Fakes(api=lambda query: FOUND))
    refused: list[Callable[[], Any]] = [
        lambda: engine.run_stage("mixed", "generate", QUESTION),
        lambda: engine.run_pipeline("mixed", "query", QUESTION),
        lambda: engine.describe("mixed", "generate"),  # it was never checked, so the target would be asked
        lambda: engine.describe("mixed", "retrieve", live=True),
        lambda: engine.trial("mixed").__enter__(),
    ]
    with engine.trial("mixed") as trial:
        for _ in range(2):  # before its first run and after it
            for call in refused:
                began = time.monotonic()
                error = in_thread(call)()
                assert type(error) is WorkerError and "a comparison is running" in str(error)
                assert "`stop_project`" in str(error) and time.monotonic() - began < 1
            assert [project.state for project in engine.projects()] == ["busy", "stopped", "stopped"]
            trial.run(trial.plan("query"), QUESTION)
        assert engine.run_stage("mixed", "api", QUESTION).output.documents  # this needs no process
        assert engine.run_stage("other", "retrieve", QUESTION).output.documents
    with engine.trial("toy"):
        assert engine.describe("toy", "retrieve").live is False  # the lock answers
    assert engine.run_stage("mixed", "generate", QUESTION).output.answer
    assert [project.state for project in engine.projects()] == ["running", "running", "stopped"]


def test_projects_can_be_listed_while_a_trial_ends_its_process(home: Path) -> None:
    """The listing looks whether there is a process and then takes it. The trial must not take it away in between."""
    looked, gone = threading.Event(), threading.Event()

    class Watched(dict[str, Any]):
        def __contains__(self, name: object) -> bool:
            there = super().__contains__(name)
            looked.set()
            gone.wait(0.5)
            return there

        def __delitem__(self, name: str) -> None:
            super().__delitem__(name)
            gone.set()

    fakes, listings = Fakes(), []
    engine = Engine(home, fakes)

    def listed() -> None:
        listings.append(in_thread(engine.projects))
        assert looked.wait(10)

    with engine.trial("toy") as trial:
        trial.run(trial.plan("query"), {"query": "x"})
        [workers] = [workers for workers in engine._alive if workers.connectors]
        workers.connectors = Watched(workers.connectors)
        fakes.made[0].stopping = listed
        trial.run(trial.plan("query", OTHER_ENV), {"query": "x"})
        assert gone.is_set()
        [listing] = listings
        assert [project.name for project in listing()] == ["toy"]


def test_a_trial_doesnt_open_while_a_call_is_running(home: Path) -> None:
    gate = Gate()
    fakes = Fakes(retrieve=gate)
    engine = Engine(home, fakes)
    running = in_thread(lambda: engine.run_stage("toy", "retrieve", QUESTION))
    assert gate.started.wait(10)
    began = time.monotonic()
    with pytest.raises(WorkerError, match="`stop_project`"), engine.trial("toy"):
        pass
    assert time.monotonic() - began < 1
    gate.go.set()
    assert running().output.documents
    fakes.functions["retrieve"] = StageFailed("call", "RuntimeError", "broken")
    with pytest.raises(StageFailed):
        engine.run_stage("toy", "retrieve", QUESTION)
    with engine.trial("toy"):  # neither a finished call nor a failed one is in its way
        pass


def test_a_trial_opens_right_after_a_running_call_was_stopped(home: Path) -> None:
    for _ in range(20):  # the call's thread needs a moment to notice
        gate = Gate()
        engine = Engine(home, Fakes(retrieve=gate))
        running = in_thread(lambda: engine.run_stage("toy", "retrieve", QUESTION))  # noqa: B023
        assert gate.started.wait(10)
        engine.stop("toy")
        with engine.trial("toy"):
            assert isinstance(running(), WorkerError)


def modes(fakes: Fakes) -> list[str | None]:
    return [fake.manifest.env.get("MODE") for fake in fakes.made]


def test_each_environment_has_its_process_and_no_two_are_there_at_once(home: Path) -> None:
    fakes = Fakes()
    left: list[int] = []

    def factory(manifest: Manifest) -> Fake:
        left.append(sum(fake.running for fake in fakes.made))
        return fakes(manifest)

    engine = Engine(home, factory)
    engine.run_stage("toy", "retrieve", QUESTION)
    with engine.trial("toy") as trial:
        plain, other = trial.plan("query"), trial.plan("query", OTHER_ENV)
        wide = trial.plan("query", Variant(args={"retrieve": {"k": 9}}))
        same = trial.plan("query", Variant(env=dict(plain.env)))  # the values that the manifest has too
        for plan in (plain, wide, same, plain):
            assert trial.run(plan, QUESTION).status == "ok"
        assert modes(fakes) == [None] and fakes.made[0].starts == 1  # the one that was there
        for plan in (other, other, plain, other, plain):
            assert trial.run(plan, QUESTION).status == "ok"
        assert modes(fakes) == [None, "other", None, "other", None]
    assert left == [0] * 5
    assert [fake.running for fake in fakes.made] == [False, False, False, False, True]
    engine.run_stage("toy", "retrieve", QUESTION)
    assert len(fakes.made) == 5 and fakes.made[-1].starts == 1  # its models are still loaded


@pytest.mark.parametrize("error", [None, RuntimeError("cancelled")], ids=["closed", "error"])
def test_no_process_with_a_variants_environment_outlives_the_trial(home: Path, error: Exception | None) -> None:
    fakes = Fakes()
    engine = Engine(home, fakes)
    with contextlib.suppress(RuntimeError), engine.trial("toy") as trial:
        trial.run(trial.plan("query", OTHER_ENV), QUESTION)
        assert [fake.running for fake in fakes.made] == [True]
        if error:
            raise error
    assert [fake.running for fake in fakes.made] == [False]
    engine.run_stage("toy", "retrieve", QUESTION)
    assert modes(fakes) == ["other", None]


def test_a_trial_waits_for_a_process_that_an_edit_is_still_ending(home: Path) -> None:
    fakes = Fakes()
    engine = Engine(home, fakes)
    engine.run_stage("toy", "generate", QUESTION)
    old, ending, gone = fakes.made[0], threading.Event(), threading.Event()
    old.stopping = lambda: (ending.set(), gone.wait(10))
    edit(home / "projects" / "toy_hooks.py", 'model="toy-1"', 'model="toy-2"')
    ends_it = in_thread(engine.projects)
    assert ending.wait(10)

    def open_and_run() -> list[bool]:
        with engine.trial("toy") as trial:
            running = [old.running]
            trial.run(trial.plan("query"), QUESTION)
            return running

    opening = in_thread(open_and_run)
    until(lambda: old.stops == 2 or len(fakes.made) == 2)  # it waits for the same end, or has gone on without
    gone.set()
    ends_it()
    assert opening() == [False]


@pytest.mark.parametrize("variant", [UNCHANGED, OTHER_ENV], ids=["edited baseline", "other env"])
def test_a_project_isnt_free_until_its_trials_process_is_gone(home: Path, variant: Variant) -> None:
    fakes = Fakes()
    engine = Engine(home, fakes)
    ending, gone = threading.Event(), threading.Event()

    def try_it() -> None:
        with engine.trial("toy") as trial:
            trial.run(trial.plan("query", variant), QUESTION)
            fakes.made[0].stopping = lambda: (ending.set(), gone.wait(10))
            edit(home / "projects" / "toy.toml", "env = {", 'env = { MODE = "edited",')
            engine.projects()

    trying = in_thread(try_it)
    assert ending.wait(10)
    with pytest.raises(WorkerError, match="a comparison is running"):
        engine.run_stage("toy", "retrieve", QUESTION)
    gone.set()
    trying()
    assert engine.run_stage("toy", "retrieve", QUESTION).output.documents


def test_a_trial_that_is_over_runs_nothing(home: Path) -> None:
    fakes = Fakes()
    with Engine(home, fakes).trial("toy") as trial:
        plan = trial.plan("query")
    with pytest.raises(WorkerError, match="over"):
        trial.run(plan, QUESTION)
    with pytest.raises(WorkerError, match="over"):
        trial.plan("query")
    assert fakes.made == []


def test_fresh_starts_the_process_anew_once_and_only_for_a_run(home: Path) -> None:
    fakes = Fakes()
    engine = Engine(home, fakes)
    engine.run_stage("toy", "retrieve", QUESTION)
    with engine.trial("toy", fresh=True) as trial:
        with pytest.raises(InputError):
            trial.plan("ful")
    assert [fake.running for fake in fakes.made] == [True]  # a mistake cost nothing
    with engine.trial("toy", fresh=True) as trial:
        for _ in range(2):
            trial.run(trial.plan("query"), QUESTION)
    assert [(fake.running, fake.starts) for fake in fakes.made] == [(False, 1), (True, 1)]


@pytest.mark.parametrize("variant", [Variant(), OTHER_ENV], ids=["baseline", "other env"])
@pytest.mark.parametrize("end", [Engine.close, lambda engine: engine.stop("toy")], ids=["close", "stop"])
@pytest.mark.parametrize("during", [True, False], ids=["during a run", "between runs"])
def test_a_stopped_trial_says_so_and_starts_nothing(
    home: Path, variant: Variant, end: Callable[[Engine], Any], during: bool
) -> None:
    gate = Gate()
    fakes = Fakes(retrieve=gate)
    engine = Engine(home, fakes)
    with engine.trial("toy") as trial:
        plan = trial.plan("query", variant)
        running = in_thread(lambda: trial.run(plan, QUESTION))
        assert gate.started.wait(10)
        if not during:
            gate.go.set()
            assert running().status == "ok"
        end(engine)
        if during:
            assert isinstance(running(), TrialStopped)
        for _ in range(2):
            with pytest.raises(TrialStopped, match="toy was stopped"):
                trial.run(plan, QUESTION)
            with pytest.raises(TrialStopped, match="toy was stopped"):
                trial.plan("query")
        assert [(fake.starts, fake.running) for fake in fakes.made] == [(1, False)]


def test_a_stopped_project_is_free_before_its_trial_is_closed(home: Path) -> None:
    """Whoever holds the trial may take a moment to notice."""
    engine = Engine(home, Fakes())
    with engine.trial("toy") as stopped:
        stopped.run(stopped.plan("query"), QUESTION)
        assert engine.stop("toy") is True
        assert engine.run_stage("toy", "retrieve", QUESTION).output.documents
        with engine.trial("toy") as second:
            plan = second.plan("query")
            with pytest.raises(TrialStopped):
                stopped.run(plan, QUESTION)
            assert second.run(plan, QUESTION).status == "ok"
    assert [project.state for project in engine.projects()] == ["running"]


def test_an_open_trial_survives_the_end_of_one_that_was_stopped(home: Path) -> None:
    engine = Engine(home, Fakes())
    first = engine.trial("toy")
    first.__enter__()
    engine.stop("toy")
    with engine.trial("toy") as second:
        first.__exit__(None, None, None)
        with pytest.raises(WorkerError, match="a comparison is running"):
            engine.run_stage("toy", "retrieve", QUESTION)
        assert second.run(second.plan("query"), QUESTION).status == "ok"


@pytest.mark.parametrize("error", [WorkerError("died"), StageTimeout(0, 60)], ids=["crash", "timeout"])
@pytest.mark.parametrize("variant", [Variant(), OTHER_ENV], ids=["baseline", "other env"])
def test_a_process_that_dies_fails_one_run_of_a_trial(home: Path, error: LyraError, variant: Variant) -> None:
    fakes = Fakes(rerank=error)
    with Engine(home, fakes).trial("toy") as trial:
        plan = trial.plan("query", variant)
        failed = trial.run(plan, QUESTION)
        assert (failed.status, failed.failed_step) == ("failed", "rerank")
        assert failed.error and failed.error.raised is error
        fakes.functions["rerank"] = rerank
        assert trial.run(plan, QUESTION).status == "ok"


def test_a_trial_keeps_the_files_as_they_were_when_it_opened(home: Path) -> None:
    fakes = Fakes()
    engine = Engine(home, fakes)
    manifest, hooks = home / "projects" / "toy.toml", home / "projects" / "toy_hooks.py"
    with engine.trial("toy") as trial:
        first = trial.run(trial.plan("full"), QUESTION)
        edit(manifest, "args = { k = 3 }", "args = { k = 1 }")
        edit(hooks, 'model="toy-1"', 'model="toy-2"')
        engine.projects()  # somebody reads the files again
        again = trial.run(trial.plan("full"), QUESTION)
        assert again.steps[0].args == {"k": 3}
        assert [step.definition for step in again.steps] == [step.definition for step in first.steps]
    run = engine.run_pipeline("toy", "full", QUESTION)
    assert run.steps[0].args == {"k": 1}
    assert run.steps[2].definition != first.steps[2].definition
    assert [fake.running for fake in fakes.made] == [False, True]


def test_an_environment_edited_during_a_trial_is_for_the_next_call(home: Path) -> None:
    fakes = Fakes()
    engine = Engine(home, fakes)
    with engine.trial("toy") as trial:
        trial.run(trial.plan("query"), QUESTION)
        edit(home / "projects" / "toy.toml", "env = {", 'env = { MODE = "edited",')
        assert [project.state for project in engine.projects()] == ["busy"]
        for variant in (OTHER_ENV, Variant()):
            trial.run(trial.plan("query", variant), QUESTION)
            assert [fake.running for fake in fakes.made].count(True) == 1
    assert [fake.running for fake in fakes.made] == [False] * 3  # nobody could use the last one again
    engine.run_stage("toy", "retrieve", QUESTION)
    assert modes(fakes) == [None, "other", None, "edited"]


@pytest.mark.parametrize("change", ["edited", "deleted"])
def test_a_process_started_after_an_edit_of_the_hooks_gets_them_as_they_were(home: Path, change: str) -> None:
    hooks = home / "projects" / "toy_hooks.py"
    before = hooks.read_bytes()
    fakes = Fakes()
    engine = Engine(home, fakes)
    with engine.trial("toy") as trial:
        trial.run(trial.plan("full"), QUESTION)
        assert fakes.made[0].manifest.hooks == hooks
        if change == "edited":
            edit(hooks, 'model="toy-1"', 'model="toy-2"')
        else:
            hooks.unlink()
        for variant in (Variant(), OTHER_ENV, Variant()):
            trial.run(trial.plan("full", variant), QUESTION)
        used = [fake.manifest.hooks for fake in fakes.made]
        assert len(used) == 3 and used[0] == hooks and used[1] == used[2] != hooks and used[1]
        assert used[1].parent == hooks.parent and used[1].read_bytes() == before
    assert not used[1].exists()
    assert [fake.running for fake in fakes.made] == [False] * 3


@pytest.mark.parametrize("copied", [False, True])
def test_hooks_whose_folder_is_gone_during_a_trial_are_kept_too(home: Path, copied: bool) -> None:
    hooks = home / "projects" / "own" / "toy_hooks.py"
    hooks.parent.mkdir()
    (home / "projects" / "toy_hooks.py").rename(hooks)
    edit(home / "projects" / "toy.toml", '"toy_hooks.py"', '"own/toy_hooks.py"')
    before = hooks.read_bytes()
    fakes = Fakes()
    engine = Engine(home, fakes)
    with engine.trial("toy") as trial:
        if copied:
            edit(hooks, 'model="toy-1"', 'model="toy-2"')
        trial.run(trial.plan("query"), QUESTION)
        shutil.rmtree(hooks.parent)
        done = trial.run(trial.plan("query", OTHER_ENV), QUESTION)
        assert done.status == "ok", done.error
        used = fakes.made[1].manifest.hooks
        assert used and used.read_bytes() == before
    assert not used.exists()


def test_a_copy_of_the_hooks_goes_even_if_it_is_being_read_when_the_trial_ends(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As a virus scanner does. Windows refuses to delete a file that somebody has open; elsewhere this proves little."""
    delete = Path.unlink

    def unlink(path: Path, missing_ok: bool = False) -> None:
        try:
            delete(path, missing_ok)
        except PermissionError:
            reader.close()
            raise

    fakes = Fakes()
    engine = Engine(home, fakes)
    with engine.trial("toy") as trial:
        edit(home / "projects" / "toy_hooks.py", 'model="toy-1"', 'model="toy-2"')
        trial.run(trial.plan("full"), QUESTION)
        copied = fakes.made[0].manifest.hooks
        assert copied and copied != home / "projects" / "toy_hooks.py"
        reader = copied.open("rb")
        monkeypatch.setattr(Path, "unlink", unlink)
    reader.close()
    assert not copied.exists()


def test_a_trials_process_that_loads_edited_hooks_isnt_reused(home: Path) -> None:
    """The edit comes before the first run, and is taken back after the last one."""
    hooks = home / "projects" / "toy_hooks.py"
    fakes = Fakes()
    engine = Engine(home, fakes)
    with engine.trial("toy") as trial:
        edit(hooks, 'model="toy-1"', 'model="toy-2"')
        trial.run(trial.plan("full"), QUESTION)
    edit(hooks, 'model="toy-2"', 'model="toy-1"')
    engine.run_pipeline("toy", "full", QUESTION)
    assert [(fake.manifest.hooks == hooks, fake.running) for fake in fakes.made] == [(False, False), (True, True)]


def test_a_trial_warns_once_per_plan(home: Path) -> None:
    check(home, "retrieve")
    fakes = Fakes(retrieve=lost_formatted)
    with Engine(home, fakes).trial("toy") as trial:
        plans = [trial.plan("query"), trial.plan("query", OTHER_ENV)]
        for plan in plans:
            first, second = trial.run(plan, QUESTION), trial.run(plan, QUESTION)
            assert "`formatted` is gone" in first.steps[0].warnings[0]
            assert "never been checked" in first.steps[1].warnings[0]
            assert (
                [step.warnings for step in second.steps] == [step.output.warnings for step in second.steps] == [[], []]
            )


def test_what_a_run_does_to_its_args_is_gone_in_the_next(home: Path) -> None:
    def forgetful(query_text: str, k: int = 3, where: Any = None) -> Any:
        where["seen"].append(query_text)
        return FOUND

    with Engine(home, Fakes(retrieve=forgetful)).trial("toy") as trial:
        plan = trial.plan("query", Variant(args={"retrieve": {"where": {"seen": []}}}))
        for _ in range(2):
            assert trial.run(plan, QUESTION).steps[0].args["where"] == {"seen": ["x"]}


def test_a_trial_of_services_only(home: Path) -> None:
    add_project(home, "api", API + '[pipelines.api]\nsteps = ["api"]\n', keep=False)
    engine = Engine(home, Fakes(FakeService, api=lambda query: FOUND))
    with engine.trial("api", fresh=True) as trial:
        assert trial.run(trial.plan("api"), QUESTION).status == "ok"
        assert engine.projects()[0].state == "busy"
    assert engine.projects()[0].state == "running"


def test_a_closed_engine_has_only_stopped_trials(home: Path) -> None:
    engine = Engine(home, Fakes())
    engine.close()
    with engine.trial("toy") as trial, pytest.raises(TrialStopped):
        trial.plan("query")


def test_a_trial_of_a_project_that_isnt_there(home: Path) -> None:
    engine = Engine(home, Fakes())
    with pytest.raises(NotFoundError, match="unknown project 'toi'. Known: toy"), engine.trial("toi"):
        pass


# --- what a model was given, and answers that are taken over ------------------------------------------------------

GIVEN = """
[stages.cited]
kind = "generate"
call = "hooks:cited"
input = { query = "query", documents = "documents" }
output = { given = "context" }

[stages.closed]
kind = "generate"
call = "hooks:closed"
input = { query = "query" }

[pipelines.cited]
steps = ["retrieve", "cited", "evaluate"]

[pipelines.closed]
steps = ["retrieve", "closed"]

[pipelines.early]
steps = ["generate", "retrieve"]

[pipelines.twice]
steps = ["closed", "retrieve", "generate", "evaluate"]

[pipelines.undone]
steps = ["retrieve", "generate", "closed"]
"""


def cited(query: str, documents: Any = None) -> Any:
    context = [f"[From: {found['id']}]\n{found['content']}" for found in documents or []]
    return {"answer": "They purr.", "context": context}


def closed(query: str) -> Any:
    return {"answer": "They purr.", "sources": [{"content": "Cats"}]}


def answering(home: Path, **functions: Any) -> tuple[Engine, Fakes]:
    """An engine with a project `more`: the toy with stages that say what their model was given, or don't."""
    add_project(home, "more", GIVEN)
    fakes = Fakes(**{"cited": cited, "closed": closed, **functions})
    return Engine(home, fakes), fakes


def test_an_answer_says_what_its_model_was_given(home: Path) -> None:
    """What the stage says itself, else the documents Lyra passed in; never those that the stage returns."""
    engine, _ = answering(home)

    def given(pipeline: str, **more: str) -> list[list[str] | None]:
        return [step.given for step in engine.run_pipeline("more", pipeline, {"query": "x", **more}).steps]

    dog, cat = FOUND[1]["content"], FOUND[0]["content"]
    assert given("full", reference="y") == [None, None, [dog, cat], None]
    assert given("cited", reference="y") == [None, [f"[From: cat]\n{cat}", f"[From: dog]\n{dog}"], None]
    assert given("closed") == [None, None]
    assert engine.run_stage("more", "generate", {"query": "x"}).given is None
    assert engine.run_stage("more", "generate", {"query": "x", "documents": []}).given == []


@pytest.mark.parametrize(
    ("pipeline", "step", "known"),
    [
        ("query", None, False),
        ("full", "generate", True),
        ("cited", "cited", True),
        ("closed", "closed", False),
        ("early", "generate", False),  # no document step has run by then
        ("twice", "generate", True),
        ("undone", "closed", False),  # the last one gives the answer
    ],
)
def test_a_plan_knows_whether_its_answers_can_be_judged(
    home: Path, pipeline: str, step: str | None, known: bool
) -> None:
    with answering(home)[0].trial("more") as trial:
        plan = trial.plan(pipeline)
    assert (plan.answer_step.name if plan.answer_step else None, plan.says_what_was_given) == (step, known)


def reordered(query: str, search_results: Any, how: str = "") -> Any:
    """Passes the documents on, changed in one way."""
    first, *others = [{**found, "score": 0.5} for found in search_results]
    changes: dict[str, Any] = {
        "order": [*others, first],
        "score": [{**first, "score": 0.6}, *others],
        "metadata": [{**first, "metadata": {"page": 2}}, *others],
        "text": [{**first, "content": "Cats."}, *others],
        "id": [{**first, "id": "cat-2"}, *others],
        "fewer": [first],
    }
    return changes.get(how, [first, *others])


@pytest.mark.parametrize(
    ("variant", "asked_again"),
    [
        (Variant(), False),
        (Variant(args={"rerank": {"how": "nothing"}}), False),
        (Variant(args={"evaluate": {"strict": True}}), False),
        *((Variant(args={"rerank": {"how": how}}), True) for how in ("order", "score", "metadata", "text", "id")),
        (Variant(args={"rerank": {"how": "fewer"}}), True),
        (Variant(args={"generate": {"style": "plain"}}), True),  # it was not set before
        (OTHER_ENV, True),
    ],
    ids=str,
)
def test_an_answer_is_taken_over_only_if_nothing_its_stage_gets_has_changed(
    home: Path, variant: Variant, asked_again: bool
) -> None:
    def judge(answer: str, reference: str, contexts: Any, strict: bool = False) -> Any:
        return {"overlap": 0.5}

    engine, fakes = answering(home, rerank=reordered, evaluate=judge)
    ask = {"query": "x", "reference": "y"}
    with engine.trial("more") as trial:
        first = trial.run(trial.plan("full"), ask)
        known = {step.inputs: step.output for step in first.steps}
        fakes.functions["generate"] = lambda query, documents, style="": {"answer": "They bark."}
        second = trial.run(trial.plan("full", variant), ask, known)
        third = trial.run(trial.plan("full", variant), {**ask, "query": "other"}, known)
    assert [step.reused for step in first.steps] == [False] * 4
    assert [step.reused for step in second.steps] == [False, False, not asked_again, False]
    assert second.steps[2].output.answer == ("They bark." if asked_again else "They purr.")
    assert not any(step.reused for step in third.steps)
    names = [name for name, _ in fakes.calls]
    assert names.count("evaluate") == 3 and names.count("generate") == 2 + asked_again


def test_an_answer_that_is_taken_over_is_as_good_as_a_new_one(home: Path) -> None:
    engine, _ = answering(home)
    ask = {"query": "x", "reference": "y"}
    with engine.trial("more") as trial:
        plan = trial.plan("cited")
        first = trial.run(plan, ask)
        assert not trial.run(plan, ask).steps[1].reused  # nothing is remembered behind the caller's back
        known = {step.inputs: step.output for step in first.steps if step.stage == "cited"}
        second = trial.run(plan, ask, known)
    old, new = first.steps[1], second.steps[1]
    assert (new.output, new.given, new.args, new.documents_in) == (old.output, old.given, old.args, old.documents_in)
    assert new.inputs == old.inputs and new.definition == old.definition
    assert second.steps[2].output.scores == first.steps[2].output.scores
