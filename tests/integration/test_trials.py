"""Trials with real worker processes: which environment each run gets, and that there is never a second process.

`toy/process.py` writes down, whenever a process imports it, which earlier ones are still alive.
"""

from __future__ import annotations

import shutil
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from lyra.engine import Engine, PipelineRun, Trial
from lyra.errors import TrialStopped
from lyra.manifest import Variant, load_manifest
from tests.toy import TOY_ROOT, events, make_home
from tests.unit.test_engine import edit, in_thread
from tests.unit.test_process import end, exists, wait_for

QUESTION = {"query": "x"}
PROCESS = """
[stages.process]
kind = "retrieve"
call = "toy.process:find"
input = { query = "query" }

[stages.hook]
kind = "rerank"
call = "hooks:tag"
input = { query = "query", documents = "documents" }

[pipelines.process]
steps = ["process"]

[pipelines.hook]
steps = ["process", "hook"]

[variants.strict]
env = { TOY_MODE = "strict" }

[variants.loose]
env = { TOY_MODE = "loose" }
"""
TAG = """

def tag(query, documents):
    from pathlib import Path

    beside = Path(__file__).with_name("words.txt").read_text()
    return [{**document, "content": "first" + beside} for document in documents]
"""


@pytest.fixture
def home(tmp_path: Path) -> Path:
    root = tmp_path / "toy rag"
    shutil.copytree(TOY_ROOT, root, ignore=shutil.ignore_patterns("__pycache__"))
    home = make_home(tmp_path, root)
    manifest, hooks = home / "projects" / "toy.toml", home / "projects" / "toy_hooks.py"
    text = manifest.read_text(encoding="utf-8").replace("env = {", 'env = { TOY_MODE = "manifest",')
    manifest.write_text(text + PROCESS, encoding="utf-8")
    hooks.write_text(hooks.read_text(encoding="utf-8") + TAG, encoding="utf-8")
    hooks.with_name("words.txt").write_text(" words", encoding="utf-8")
    return home


@pytest.fixture
def engine(home: Path) -> Iterator[Engine]:
    engine = Engine(home)
    yield engine
    engine.close()


@pytest.fixture
def variants(home: Path) -> dict[str, Variant]:
    return load_manifest(home / "projects" / "toy.toml").variants


def seen(run: PipelineRun) -> tuple[str, int]:
    """The mode and the pid of the process that answered."""
    assert run.status == "ok", run.error
    (document,) = run.steps[-1].output.documents or []
    return document.content, document.metadata["pid"]


def processes(home: Path) -> list[int]:
    """All there have been. Fails if one of them wasn't the only one when it started."""
    started = [event.split(maxsplit=3) for event in events(home) if event.startswith("process ")]
    assert [beside for *_, beside in started] == ["[]"] * len(started)
    return [int(pid) for _, pid, *_ in started]


def in_modes(trial: Trial, variants: dict[str, Variant], *names: str) -> list[str]:
    plans = [trial.plan("process", variants.get(name, Variant())) for name in names]
    return [seen(trial.run(plan, QUESTION))[0] for plan in plans for _ in range(2)]


def test_each_run_gets_its_environment_and_no_two_processes_are_there(
    engine: Engine, home: Path, variants: dict[str, Variant]
) -> None:
    before = seen(engine.run_pipeline("toy", "process", QUESTION))
    with engine.trial("toy") as trial:
        assert in_modes(trial, variants, "baseline", "strict", "loose", "baseline") == [
            *["manifest"] * 2,
            *["strict"] * 2,
            *["loose"] * 2,
            *["manifest"] * 2,
        ]
    after = seen(engine.run_pipeline("toy", "process", QUESTION))
    pids = processes(home)
    assert before == ("manifest", pids[0]) and after == ("manifest", pids[3]) and len(pids) == 4
    assert [exists(pid) for pid in pids] == [False, False, False, True]


def test_an_edited_environment_waits_for_the_end_of_the_trial(
    engine: Engine, home: Path, variants: dict[str, Variant]
) -> None:
    with engine.trial("toy") as trial:
        assert in_modes(trial, variants, "baseline") == ["manifest"] * 2
        edit(home / "projects" / "toy.toml", '"manifest"', '"edited"')
        assert [project.state for project in engine.projects()] == ["busy"]
        assert in_modes(trial, variants, "strict", "baseline") == [*["strict"] * 2, *["manifest"] * 2]
    assert [exists(pid) for pid in processes(home)] == [False] * 3
    assert seen(engine.run_pipeline("toy", "process", QUESTION))[0] == "edited"
    assert len(processes(home)) == 4


@pytest.mark.parametrize("how", ["closed", "error", "engine closed", "stopped"])
def test_no_process_of_a_variant_is_left(engine: Engine, home: Path, variants: dict[str, Variant], how: str) -> None:
    class Cancelled(Exception):
        pass

    try:
        with engine.trial("toy") as trial:
            assert in_modes(trial, variants, "strict") == ["strict"] * 2
            if how == "error":
                raise Cancelled
            if how in ("engine closed", "stopped"):
                engine.close() if how == "engine closed" else engine.stop("toy")
                assert [exists(pid) for pid in processes(home)] == [False]
    except Cancelled:
        pass
    assert [exists(pid) for pid in processes(home)] == [False]


@pytest.mark.parametrize("end_it", [Engine.close, lambda engine: engine.stop("toy")], ids=["close", "stop"])
def test_a_stop_during_a_run_ends_the_trial(
    engine: Engine, home: Path, variants: dict[str, Variant], end_it: Callable[[Engine], Any]
) -> None:
    never = {"process": {"wait_for": str(home / "never")}}
    with engine.trial("toy") as trial:
        plan = trial.plan("process", Variant(args=never, env=variants["strict"].env))
        running = in_thread(lambda: trial.run(plan, QUESTION))
        wait_for(lambda: any(event.startswith("find") for event in events(home)), 30)
        end_it(engine)
        assert isinstance(running(), TrialStopped)
        with pytest.raises(TrialStopped):
            trial.run(plan, QUESTION)
    assert [exists(pid) for pid in processes(home)] == [False]


def test_a_killed_process_fails_one_run(engine: Engine, home: Path, variants: dict[str, Variant]) -> None:
    with engine.trial("toy") as trial:
        for name in ("baseline", "strict"):
            variant = variants.get(name, Variant())
            plan, deadly = (
                trial.plan("process", variant.model_copy(update={"args": args}))
                for args in ({}, {"process": {"die": True}})
            )
            first = seen(trial.run(plan, QUESTION))
            failed = trial.run(deadly, QUESTION)
            assert failed.status == "failed" and failed.error and "exit code 7" in failed.error.text
            again = seen(trial.run(plan, QUESTION))
            assert again[0] == first[0] and again[1] != first[1]
            end(again[1])  # while nothing runs
            wait_for(lambda pid=again[1]: not exists(pid))
            assert seen(trial.run(plan, QUESTION))[0] == first[0]
    processes(home)


def test_only_fresh_loads_changed_code(engine: Engine, home: Path, tmp_path: Path) -> None:
    def version(fresh: bool) -> int:
        with engine.trial("toy", fresh=fresh) as trial:
            runs = [trial.run(trial.plan("process"), QUESTION) for _ in range(2)]
        assert seen(runs[0]) == seen(runs[1])
        (document,) = runs[0].steps[0].output.documents or []
        return int(document.metadata["version"])

    assert version(fresh=False) == 1
    edit(
        tmp_path / "toy rag" / "toy" / "process.py", "VERSION = 1", "VERSION = 22"
    )  # another size: .pyc files go by it
    assert version(fresh=False) == 1
    assert version(fresh=True) == 22
    assert len(processes(home)) == 2


def test_a_process_of_a_trial_never_loads_hooks_that_were_edited_during_it(
    engine: Engine, home: Path, variants: dict[str, Variant]
) -> None:
    def answers(trial: Trial) -> list[str]:
        runs = [trial.run(trial.plan("hook", variant), QUESTION) for variant in (Variant(), variants["strict"])]
        assert [run.error for run in runs] == [None, None]
        return [(run.steps[-1].output.documents or [])[0].content for run in runs]

    files = sorted((home / "projects").iterdir())
    with engine.trial("toy") as trial:
        edit(home / "projects" / "toy_hooks.py", '"first"', '"second"')
        assert answers(trial) == ["first words", "first words"]
    assert sorted((home / "projects").iterdir()) == files
    with engine.trial("toy") as trial:
        assert answers(trial) == ["second words", "second words"]


def test_a_call_and_a_trial_refuse_each_other_at_once(engine: Engine, home: Path) -> None:
    go = home / "go"
    waiting = {"process": {"wait_for": str(go)}}

    def refused(call: Callable[[], Any]) -> str:
        began = time.monotonic()
        error = in_thread(call)()
        assert time.monotonic() - began < 1
        return str(error)

    running = in_thread(lambda: engine.run_pipeline("toy", "process", QUESTION, waiting))
    wait_for(lambda: any(event.startswith("find") for event in events(home)), 30)
    assert "a call of toy is running" in refused(lambda: engine.trial("toy").__enter__())
    go.touch()
    assert seen(running())[0] == "manifest"

    go.unlink()
    with engine.trial("toy") as trial:
        plan = trial.plan("process", Variant(args=waiting))
        running = in_thread(lambda: trial.run(plan, QUESTION))
        wait_for(lambda: len([event for event in events(home) if event.startswith("find")]) == 2)
        assert "a comparison is running" in refused(lambda: engine.run_stage("toy", "process", QUESTION))
        go.touch()
        assert seen(running())[0] == "manifest"
    assert len(processes(home)) == 1
