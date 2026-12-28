"""PythonConnector with real worker processes."""

from __future__ import annotations

import os
import random
import shutil
import signal
import subprocess
import sys
import threading
import time
import venv
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from lyra.errors import ContractError, InputError, LyraError, ShapeError, StageFailed, StageTimeout, WorkerError
from lyra.manifest import Manifest, Stage
from lyra.models import Mapping, StageOutput
from lyra.runtime import jobs, process
from lyra.runtime.process import PythonConnector

TARGETS = Path(__file__).resolve().parents[1] / "fixtures" / "process_targets"


def stage(call: str, timeout: float = 20, cold: float = 20, name: str = "s") -> Stage:
    call = call if ":" in call else f"target:{call}"
    return Stage(
        name=name, kind="retrieve", call=call, input={"query": "query"}, timeout_s=timeout, cold_timeout_s=cold
    )


def run(connector: PythonConnector, call: str | Stage, query: str = "q", **args: Any) -> StageOutput:
    one = stage(call) if isinstance(call, str) else call
    return connector.call(one, {"query": query}, args, Mapping(), detect=True)


def pid_of(output: StageOutput) -> int:
    assert output.documents
    return int(output.documents[0].id)


def exists(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x00100000, False, pid)
        if not handle:
            return False
        waiting = ctypes.windll.kernel32.WaitForSingleObject(handle, 0) != 0
        ctypes.windll.kernel32.CloseHandle(handle)
        return waiting
    if sys.platform == "darwin":
        state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout
        return bool(state.strip()) and not state.startswith("Z")
    try:
        os.kill(pid, 0)
        # Its other threads can be there, and hold its pipes, for some milliseconds after the main one.
        others = len(os.listdir(f"/proc/{pid}/task")) > 1
        return others or Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] != "Z"
    except (ProcessLookupError, FileNotFoundError):
        return False


def end(pid: int) -> None:
    """What a crash, `kill -9` or the Task Manager does."""
    os.kill(pid, 15 if os.name == "nt" else 9)


def wait_for(condition: Callable[[], Any], within: float = 5) -> Any:
    deadline = time.monotonic() + within
    while not (value := condition()):
        assert time.monotonic() < deadline, "it didn't happen in time"
        time.sleep(0.02)
    return value


def lines(path: Path, count: int) -> list[int]:
    """The pids a target has written, once there are `count`."""

    def read() -> list[str]:
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        return text.split() if text.count("\n") >= count else []

    return [int(pid) for pid in wait_for(read, 15)]


Make = Callable[..., PythonConnector]


@pytest.fixture
def make(tmp_path: Path) -> Iterator[Make]:
    made: list[PythonConnector] = []

    def connector(root: Path = TARGETS, python: str = sys.executable, **rest: Any) -> PythonConnector:
        stages = {"s": stage("echo")}
        manifest = Manifest(name="demo", path=tmp_path, root=root, python=Path(python), stages=stages, **rest)
        made.append(PythonConnector(manifest))
        return made[-1]

    yield connector
    for one in made:
        one.stop()


def in_background(action: Callable[[], Any]) -> Callable[[], Any]:
    """Start it on a thread; the result, or what it raised, is returned by calling what this returns."""
    results: list[Any] = []

    def work() -> None:
        try:
            results.append(action())
        except LyraError as error:
            results.append(error)

    thread = threading.Thread(target=work, daemon=True)
    thread.start()

    def result() -> Any:
        thread.join(30)
        assert results, "the call never came back"
        return results[0]

    return result


# --- one worker, kept ----------------------------------------------------------------------------------------


def test_the_first_call_starts_a_worker_that_the_next_one_uses(make: Make) -> None:
    connector = make()
    assert connector.state() == "stopped" and connector.worker_id() is None
    first, second = run(connector, "echo", "é 日本"), run(connector, "echo")
    assert first.documents and first.documents[0].content == "é 日本"
    assert pid_of(first) == pid_of(second) != os.getpid()
    assert first.cold and not second.cold
    assert connector.state() == "running" and connector.worker_id() is not None


def test_describe_gives_the_parameters_and_leaves_the_stage_cold(make: Make) -> None:
    connector = make()
    description = connector.describe(stage("echo"))
    assert [(p.name, p.required, p.bound_to) for p in description.params] == [
        ("query", True, "query"),
        ("times", False, None),
    ]
    assert run(connector, "echo").cold


def test_what_the_worker_reports_becomes_lyras_errors(make: Make) -> None:
    connector = make()
    with pytest.raises(StageFailed, match="RuntimeError during call: can't do q"):
        run(connector, "fail")
    with pytest.raises(ShapeError) as shape:
        run(connector, "shapeless")
    assert shape.value.field == "documents"
    with pytest.raises(ContractError, match=r"no parameter 'k'.*It accepts: query, times") as bind:
        run(connector, "echo", k=3)
    assert [param.name for param in bind.value.params] == ["query", "times"]
    with pytest.raises(StageFailed, match="torch_xyz"):  # D2
        run(connector, "broken:anything")

    class TooDeep(dict[str, Any]):
        """How deep a value may go before JSON gives up differs by Python and system."""

        def items(self) -> Any:
            raise RecursionError

    for unsendable in (object(), TooDeep(a=1)):
        with pytest.raises(InputError, match="JSON"):
            run(connector, "echo", times=unsendable)
    assert connector.worker_id() is not None and run(connector, "echo").cold


def test_arguments_and_answers_larger_than_a_pipe(make: Make) -> None:
    [document] = run(make(), "echo", "é" * 500_000, times=2).documents or []
    assert len(document.content) == 1_000_000


def test_a_megabyte_of_stderr_during_a_call(make: Make) -> None:
    assert run(make(), "chatty").documents


# --- what the worker is started with -------------------------------------------------------------------------


def test_the_environment_of_the_target(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    scripts = str(Path(sys.prefix) / ("Scripts" if os.name == "nt" else "bin"))
    monkeypatch.setenv("VIRTUAL_ENV", "ours")
    monkeypatch.setenv("PYTHONPATH", "ours")
    monkeypatch.setenv("PYTHONHOME", "ours")
    monkeypatch.setenv("UV_PROJECT", "ours")
    monkeypatch.setenv("KEPT", "yes")
    monkeypatch.setenv("PATH", os.pathsep.join([scripts, os.environ["PATH"]]))
    output = run(make(env={"MODEL": "é", "KEPT": "over"}), "environment")
    assert output.documents
    seen = output.documents[0].metadata
    assert seen.keys().isdisjoint(("VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME", "UV_PROJECT"))
    assert seen["MODEL"] == "é" and seen["KEPT"] == "over" and seen["PYTHONIOENCODING"] == "utf-8"
    assert scripts not in seen["PATH"].split(os.pathsep) and seen["PATH"]


def test_a_root_with_spaces_and_other_letters(make: Make, tmp_path: Path) -> None:
    root = tmp_path / "mga dokumento é 日本"
    shutil.copytree(TARGETS, root)
    output = run(make(root=root), "environment")
    assert output.documents and Path(output.documents[0].metadata["cwd"]) == root


def test_an_interpreter_that_cannot_serve(make: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(WorkerError, match="couldn't be started"):
        run(make(python=str(tmp_path / "no-python")), "echo")
    with pytest.raises(WorkerError, match="couldn't be started"):
        run(make(env={"A=B": "x"}), "echo")
    script = tmp_path / "script.py"
    monkeypatch.setattr(process, "SCRIPT", script)
    script.write_text("raise SystemExit('bad interpreter')", encoding="utf-8")
    with pytest.raises(WorkerError, match=r"exit code 1\)\n(?s:.*)bad interpreter"):
        run(make(), "echo")
    script.write_text("print('hello')\ninput()", encoding="utf-8")
    with pytest.raises(WorkerError, match="isn't a reply while it started"):
        run(make(), "echo")
    monkeypatch.setattr(process, "READY_WITHIN_S", 0.3)
    script.write_text("import time\ntime.sleep(60)", encoding="utf-8")
    with pytest.raises(WorkerError, match="ready within 0.3 s"):
        run(make(), "echo")


@pytest.mark.parametrize(
    "reply",
    ["nonsense", '{"id": 0, "ok": true, "data": {}}', "[]", '{"id": 0}', pytest.param("[" * 200_000, id="deep")],
)
def test_a_line_that_is_no_reply_ends_the_worker(
    make: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reply: str
) -> None:
    script = tmp_path / "script.py"
    script.write_text(
        "import json, os, time\nprint(json.dumps({'ready': True, 'pid': os.getpid()}), flush=True)\n"
        f"input()\nprint({reply!r}, flush=True)\ntime.sleep(60)",
        encoding="utf-8",
    )
    monkeypatch.setattr(process, "SCRIPT", script)
    connector = make()
    with pytest.raises(WorkerError, match="isn't a reply during the call"):
        run(connector, "echo")
    assert connector.state() == "stopped"


# --- limits --------------------------------------------------------------------------------------------------


def test_waiting_and_running_have_separate_clocks(make: Make, tmp_path: Path) -> None:
    connector, started = make(), tmp_path / "started"
    run(connector, "echo")
    long_call = in_background(lambda: run(connector, "slow", seconds=2, started=str(started)))
    lines(started, 1)
    asked = time.perf_counter()
    with pytest.raises(StageTimeout) as refused:  # D10
        run(connector, stage("other", cold=0.3))
    assert time.perf_counter() - asked < 1
    assert refused.value.ran_s == 0 and refused.value.waited_s > 0.29
    assert long_call().documents


def test_a_warm_stage_waits_no_longer_than_it_may_run(make: Make, tmp_path: Path) -> None:
    connector, started = make(), tmp_path / "started"
    run(connector, "echo")
    long_call = in_background(lambda: run(connector, "slow", seconds=1.5, started=str(started)))
    lines(started, 1)
    with pytest.raises(StageTimeout) as refused:
        run(connector, stage("echo", timeout=0.3))
    assert refused.value.ran_s == 0 and long_call().documents


def test_whether_a_call_is_cold_is_decided_when_it_is_sent(make: Make, tmp_path: Path) -> None:
    connector, started = make(), tmp_path / "started"
    first = in_background(lambda: run(connector, "slow", seconds=0.5, started=str(started)))
    lines(started, 1)
    with pytest.raises(StageTimeout) as late:  # the first call has made it warm by then
        run(connector, stage("slow", timeout=0.3), seconds=60)
    assert 0.29 < late.value.ran_s < 10 and first().documents


def test_describing_has_the_cold_limit(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    connector, start, limits = make(), process._timer, []
    run(connector, "echo")
    monkeypatch.setattr(process, "_timer", lambda seconds, *rest: (limits.append(seconds), start(seconds, *rest))[1])
    connector.describe(stage("echo", timeout=5, cold=50))
    assert limits[0] == 50


def test_the_time_limit_of_an_answered_call_cannot_end_the_next(
    make: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The timer can go off just as the answer comes, and get to act when another call is running."""
    connector, start, limits = make(), process._timer, []

    def recorded(seconds: float, action: Any, *args: Any) -> threading.Timer:
        limits.append(lambda: action(*args))
        return start(seconds, action, *args)

    monkeypatch.setattr(process, "_timer", recorded)
    worker = pid_of(run(connector, "echo"))
    old = limits[:2]  # of the start and of the first call
    for act in old:
        act()
    next_call = in_background(lambda: run(connector, "slow", seconds=0.5, started=str(tmp_path / "started")))
    lines(tmp_path / "started", 1)
    for act in old:
        act()
    assert pid_of(next_call()) == worker


def test_time_spent_waiting_is_not_taken_from_the_run(make: Make, tmp_path: Path) -> None:
    connector, started = make(), tmp_path / "started"
    run(connector, "slow", seconds=0)
    first = in_background(lambda: run(connector, "slow", seconds=0.8, started=str(started)))
    lines(started, 1)
    output = run(connector, stage("slow", timeout=1.2), seconds=0.8)
    assert output.waited > 0.4 and output.seconds > 0.79 and output.waited + output.seconds > 1.2
    assert first().documents


def test_a_run_over_its_limit_ends_the_worker(make: Make) -> None:
    connector = make()
    old = pid_of(run(connector, "echo"))
    with pytest.raises(StageTimeout, match="next call is cold") as late:
        run(connector, stage("slow", cold=0.3), seconds=60)
    assert late.value.ran_s > 0.29 and late.value.waited_s < 0.3
    wait_for(lambda: not exists(old))
    after = run(connector, "echo")
    assert after.cold and pid_of(after) != old


def test_each_stage_is_cold_until_it_has_succeeded(make: Make) -> None:
    connector = make()
    run(connector, stage("echo", name="a"))
    with pytest.raises(StageFailed):
        run(connector, stage("fail", name="b"))
    slow = stage("slow", timeout=0.1, cold=20, name="b")  # the same name with another call is another stage
    assert run(connector, slow, seconds=0.5).cold
    with pytest.raises(StageTimeout):
        run(connector, slow, seconds=0.5)


@pytest.mark.skipif(os.name == "nt", reason="on Windows a waiting main thread can't be interrupted")
def test_the_answer_to_an_interrupted_call_reaches_nobody_else(make: Make, tmp_path: Path) -> None:
    connector, started = make(), tmp_path / "started"

    def interrupt() -> None:
        lines(started, 1)
        os.kill(os.getpid(), signal.SIGINT)

    interrupting = in_background(interrupt)
    with pytest.raises(KeyboardInterrupt):
        run(connector, "slow", "first", seconds=0.5, started=str(started))
        time.sleep(10)
    [document] = run(connector, "echo", "second").documents or []
    assert document.content == "second"
    interrupting()


# --- death and replacement -----------------------------------------------------------------------------------


def test_a_worker_that_died_between_calls_is_replaced(make: Make) -> None:
    connector = make()
    old, number = pid_of(run(connector, "echo")), connector.worker_id()
    end(old)
    wait_for(lambda: connector.state() == "stopped")
    assert connector.worker_id() is None
    assert pid_of(run(connector, "echo")) != old and connector.worker_id() not in (None, number)


@pytest.mark.parametrize("kind", ["as the tests", "venv"])
def test_a_worker_that_died_a_moment_ago_is_replaced(make: Make, tmp_path: Path, kind: str) -> None:
    """On Windows a venv's `python.exe` is there a few milliseconds longer than the interpreter it started. The one
    that Python's own venv makes also keeps the pipes open, so that a request seems to be sent."""
    python = Path(sys.executable)
    if kind == "venv":
        venv.create(tmp_path / "venv", symlinks=os.name != "nt")
        python = tmp_path / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    connector = make(python=str(python))
    for _ in range(8):
        old = pid_of(run(connector, "echo"))
        end(old)
        while exists(old):
            pass
        assert pid_of(run(connector, "echo")) != old


def test_a_helper_that_ends_does_not_take_the_worker_along(make: Make, tmp_path: Path) -> None:
    """One that was started before the worker was ready, as a `sitecustomize` may do."""
    (tmp_path / "sitecustomize.py").write_text(
        f"""
import os, subprocess, sys
if os.environ.pop("HELPER", None):
    helper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1)"])
    print(helper.pid, file=open({str(tmp_path / "helper")!r}, "w"), flush=True)
""",
        encoding="utf-8",
    )
    connector = make(env={"PYTHONPATH": str(tmp_path), "HELPER": "yes"})
    worker = pid_of(run(connector, "echo"))
    [helper] = lines(tmp_path / "helper", 1)
    wait_for(lambda: not exists(helper))
    again = run(connector, "echo")
    assert pid_of(again) == worker and not again.cold


def test_a_stop_while_a_bad_line_is_judged_is_told(make: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = tmp_path / "script.py"
    script.write_text("import time\nprint('hello', flush=True)\ntime.sleep(60)", encoding="utf-8")
    monkeypatch.setattr(process, "SCRIPT", script)
    connector, ends = make(), jobs.ProcessTree.ends

    def stopped_meanwhile(tree: jobs.ProcessTree, within: float) -> bool:
        connector.stop()
        return ends(tree, within)

    monkeypatch.setattr(jobs.ProcessTree, "ends", stopped_meanwhile)
    with pytest.raises(WorkerError, match="was stopped while it started"):
        run(connector, "echo")


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows has handles")
def test_restarts_leave_no_handles_open(make: Make) -> None:
    import ctypes

    def handles() -> int:
        count, ours = ctypes.c_ulong(), ctypes.c_void_p(ctypes.windll.kernel32.GetCurrentProcess())
        ctypes.windll.kernel32.GetProcessHandleCount(ours, ctypes.byref(count))
        return count.value

    connector, before = make(), 0
    for number in range(12):
        worker = pid_of(run(connector, "echo"))
        end(worker)
        wait_for(lambda: connector.state() == "stopped")
        if number == 1:
            before = handles()
    assert handles() < before + 8


def test_an_answer_that_comes_as_the_limit_strikes(make: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The caller gets the answer, and the next one a worker that isn't about to be ended."""
    connector, start, limits, real_end = make(), process._timer, [], process._Worker.end

    def recorded(seconds: float, action: Any, *args: Any) -> threading.Timer:
        limits.append(lambda: action(*args))
        return start(seconds, action, *args)

    def slowly(worker: Any, why: Any = "") -> None:
        if why == "late":
            time.sleep(0.6)
        real_end(worker, why)

    monkeypatch.setattr(process, "_timer", recorded)
    monkeypatch.setattr(process._Worker, "end", slowly)
    call = in_background(lambda: run(connector, "slow", seconds=0.3, started=str(tmp_path / "started")))
    [old] = lines(tmp_path / "started", 1)
    striking = in_background(limits[-1])
    assert pid_of(call()) == old
    assert pid_of(run(connector, "slow", seconds=1)) != old
    striking()


@pytest.mark.parametrize("during", ["lyra-worker-stdout", "idle"])
def test_an_interruption_beside_a_call_holds_nothing(make: Make, monkeypatch: pytest.MonkeyPatch, during: str) -> None:
    connector, real, trees, begin = make(idle_timeout_s=77), threading.Thread.start, [], process.ProcessTree
    pending = [True]

    def start(thread: threading.Thread) -> None:
        name = "idle" if getattr(thread, "interval", None) == 77 else thread.name
        if name == during and pending:
            pending.clear()
            raise KeyboardInterrupt
        real(thread)

    monkeypatch.setattr(threading.Thread, "start", start)
    monkeypatch.setattr(process, "ProcessTree", lambda *how: (trees.append(begin(*how)), trees[-1])[1])
    with pytest.raises(KeyboardInterrupt):
        run(connector, "echo")
    if during != "idle":
        assert not exists(trees[0].process.pid)
    assert run(connector, stage("echo", 5, 5)).documents


def test_the_end_of_a_long_stderr_is_shown(make: Make) -> None:
    with pytest.raises(WorkerError) as failed:
        run(make(), "long_crash")
    assert str(failed.value).endswith("x end") and "start" not in str(failed.value)
    assert 1900 < str(failed.value).count("x") < 2100


@pytest.mark.parametrize("which", ["lyra-worker-stderr", "lyra-worker-stdout", "limit", "idle"])
def test_a_thread_that_cannot_be_started(make: Make, monkeypatch: pytest.MonkeyPatch, which: str) -> None:
    """As when memory runs out. The next call works again."""
    connector, real, started, trees = make(idle_timeout_s=77), threading.Thread.start, process.ProcessTree, []
    failing = [True]

    def start(thread: threading.Thread) -> None:
        seconds = getattr(thread, "interval", None)
        name = thread.name if seconds is None else "idle" if seconds == 77 else "limit"
        if name == which and failing:
            failing.clear()
            raise RuntimeError("can't start new thread")
        real(thread)

    monkeypatch.setattr(threading.Thread, "start", start)
    monkeypatch.setattr(process, "ProcessTree", lambda *how: (trees.append(started(*how)), trees[-1])[1])
    if which == "idle":
        assert run(connector, "echo").documents
    else:
        with pytest.raises(WorkerError, match="can't start new thread"):
            run(connector, "echo")
        if which != "limit":
            assert not exists(trees[0].process.pid)
    assert not failing and run(connector, stage("echo", cold=5)).documents


def test_a_worker_that_dies_during_a_call_fails_that_call_once(make: Make, tmp_path: Path) -> None:
    connector, attempts = make(), tmp_path / "attempts"
    with pytest.raises(WorkerError, match=r"ended during the call \(exit code 7\)\n(?s:.*)out of VRAM"):
        run(connector, "crash", attempts=str(attempts))
    assert len(attempts.read_text().split()) == 1
    assert run(connector, "echo").documents


def test_stopping_as_the_request_is_sent_is_a_worker_error(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    connector = make()
    run(connector, "echo")
    find = connector._live_worker

    def stopped_right_after() -> Any:
        worker = find()
        connector.stop()
        return worker

    monkeypatch.setattr(connector, "_live_worker", stopped_right_after)
    with pytest.raises(WorkerError, match="was stopped"):
        run(connector, "echo")


def test_a_late_cleanup_cannot_hit_the_replacement(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    """D5. The cleanup after a timeout hangs until the replacement is busy with a call."""
    connector, busy, real_end, first = make(), threading.Event(), jobs.ProcessTree.end, threading.Lock()
    old = pid_of(run(connector, "echo"))

    def held_back(tree: jobs.ProcessTree) -> None:
        if first.acquire(blocking=False):
            busy.wait(20)
        real_end(tree)

    monkeypatch.setattr(jobs.ProcessTree, "end", held_back)
    with pytest.raises(StageTimeout):
        run(connector, stage("slow", cold=0.3), seconds=60)
    call = in_background(lambda: run(connector, "slow", seconds=1))
    wait_for(lambda: connector.state() == "busy" and connector.worker_id())
    busy.set()
    assert pid_of(call()) != old
    wait_for(lambda: not exists(old))


def test_a_new_worker_waits_until_the_idle_one_is_gone(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two at once would hold two sets of loaded models."""
    connector, real_end = make(idle_timeout_s=0.2), jobs.ProcessTree.end
    old = pid_of(run(connector, "echo"))
    ending = threading.Event()

    def slowly(tree: jobs.ProcessTree) -> None:
        ending.set()
        time.sleep(0.5)
        real_end(tree)

    monkeypatch.setattr(jobs.ProcessTree, "end", slowly)
    assert ending.wait(10)
    starting, start = [], process.ProcessTree
    monkeypatch.setattr(process, "ProcessTree", lambda *how: (starting.append(exists(old)), start(*how))[1])
    assert pid_of(run(connector, "echo")) != old
    assert starting == [False]


# --- the whole tree ------------------------------------------------------------------------------------------


def test_a_timeout_ends_what_the_target_started_too(
    make: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On Windows a venv's `python.exe` starts the real interpreter as a child. With the job entered late, as on a
    slow machine, that child is only in it if nothing ran before."""
    pids, enter = tmp_path / "pids", jobs._enter_job
    monkeypatch.setattr(jobs, "_enter_job", lambda job, pid: (time.sleep(0.5), enter(job, pid)))
    with pytest.raises(StageTimeout):
        run(make(), stage("with_child", cold=1.5), pids=str(pids), seconds=60)
    both = lines(pids, 2)
    wait_for(lambda: not any(map(exists, both)))


def test_what_a_dead_worker_left_running_goes_with_its_replacement(make: Make, tmp_path: Path) -> None:
    connector, pids = make(), tmp_path / "pids"
    worker = pid_of(run(connector, "with_child", pids=str(pids)))
    _, child = lines(pids, 2)
    end(worker)
    wait_for(lambda: connector.state() == "stopped")
    run(connector, "echo")
    wait_for(lambda: not exists(child))


def test_no_worker_outlives_lyra(tmp_path: Path) -> None:
    pids = tmp_path / "pids"
    code = f"""
import sys; sys.path.insert(0, {str(Path(__file__).resolve().parents[2])!r})
from tests.unit.test_process import *
manifest = Manifest(name="demo", path=Path("."), root=TARGETS, python=Path(sys.executable), stages={{"s": stage("echo")}})
run(PythonConnector(manifest), "with_child", seconds=60, pids={str(pids)!r})
"""
    lyra = subprocess.Popen([sys.executable, "-c", code])
    try:
        worker, child = lines(pids, 2)
        assert exists(worker) and exists(child)
    finally:
        lyra.kill()
        lyra.wait(10)
    wait_for(lambda: not exists(worker))
    if os.name == "nt":  # elsewhere nothing ends a dead worker's children
        wait_for(lambda: not exists(child))
    else:
        end(child)


# --- stopping ------------------------------------------------------------------------------------------------


def test_stop_ends_a_running_call_and_turns_the_waiting_ones_away(make: Make, tmp_path: Path) -> None:
    connector, started = make(), tmp_path / "started"
    running = in_background(lambda: run(connector, "slow", seconds=60, started=str(started)))
    [worker] = lines(started, 1)
    waiting = in_background(lambda: run(connector, "echo"))
    time.sleep(0.1)
    asked = time.perf_counter()
    assert connector.stop() is True
    assert time.perf_counter() - asked < 5
    assert isinstance(running(), WorkerError) and "stopped during the call" in str(running())
    assert isinstance(waiting(), WorkerError) and "stopped before" in str(waiting())
    assert not exists(worker) and connector.state() == "stopped"
    assert connector.stop() is False
    with pytest.raises(WorkerError, match="stopped before"):
        run(connector, "echo")


def test_stop_while_the_worker_starts(make: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script, started = tmp_path / "script.py", tmp_path / "started"
    script.write_text(
        f"import os, time\nprint(os.getpid(), file=open({str(started)!r}, 'w'), flush=True)\ntime.sleep(60)",
        encoding="utf-8",
    )
    monkeypatch.setattr(process, "SCRIPT", script)
    connector = make()
    call = in_background(lambda: run(connector, "echo"))
    [worker] = lines(started, 1)
    assert connector.stop() is True
    assert isinstance(call(), WorkerError) and "stopped" in str(call())
    assert not exists(worker)


def test_stop_waits_for_a_worker_that_is_being_made(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    connector, making, start, trees = make(), threading.Event(), process.ProcessTree, []

    def slowly(*how: Any) -> jobs.ProcessTree:
        making.set()
        time.sleep(0.3)
        trees.append(start(*how))
        time.sleep(0.3)
        return trees[-1]

    monkeypatch.setattr(process, "ProcessTree", slowly)
    call = in_background(lambda: run(connector, "echo"))
    assert making.wait(10)
    connector.stop()
    assert trees and not exists(trees[0].process.pid)
    assert isinstance(call(), WorkerError) and "stopped" in str(call())


def test_a_second_stop_also_waits_until_the_worker_is_gone(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    connector, ending, real_end = make(), threading.Event(), jobs._end_job
    worker = pid_of(run(connector, "echo"))

    def slowly(*what: Any) -> None:
        ending.set()
        time.sleep(0.5)
        real_end(*what)

    monkeypatch.setattr(jobs, "_end_job", slowly)
    first = in_background(connector.stop)
    assert ending.wait(10)
    connector.stop()
    assert not exists(worker)
    assert first() is True


@pytest.mark.skipif(sys.platform != "linux", reason="Linux hands orphans to the first process of a container")
def test_stop_is_quick_where_lyra_inherits_orphans(tmp_path: Path) -> None:
    code = f"""
import ctypes, sys; sys.path.insert(0, {str(Path(__file__).resolve().parents[2])!r})
from tests.unit.test_process import *
assert ctypes.CDLL(None).prctl(36, 1, 0, 0, 0) == 0  # PR_SET_CHILD_SUBREAPER
manifest = Manifest(name="demo", path=Path("."), root=TARGETS, python=Path(sys.executable), stages={{"s": stage("echo")}})
connector = PythonConnector(manifest)
run(connector, "with_child", pids={str(tmp_path / "pids")!r})
asked = time.perf_counter()
connector.stop()
print(time.perf_counter() - asked)
"""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, check=True)
    assert float(done.stdout) < 2


@pytest.mark.skipif(sys.platform == "win32", reason="Windows ends a job, not a process id")
def test_a_crashed_worker_keeps_its_id_until_its_group_is_ended(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    connector, real_end, there = make(), jobs._end_job, []

    def ending(job: int, process: subprocess.Popen[bytes], deadline: float) -> None:
        there.append(process.returncode is None and Path(f"/proc/{process.pid}").exists())
        real_end(job, process, deadline)

    monkeypatch.setattr(jobs, "_end_job", ending)
    with pytest.raises(WorkerError, match="exit code 7"):
        run(connector, "crash")
    assert there == [True]
    monkeypatch.setattr(os, "waitid", lambda *_: None)  # its id now belongs to another process of Lyra's
    assert connector.state() == "stopped"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows ends a job, not a process id")
def test_a_dead_worker_keeps_its_id_until_its_group_is_ended(make: Make) -> None:
    """Once waited for, the id could belong to somebody else's processes when the group is killed."""
    connector = make()
    worker = pid_of(run(connector, "echo"))
    end(worker)
    wait_for(lambda: connector.state() == "stopped")
    assert Path(f"/proc/{worker}").exists()
    connector.stop()
    assert not Path(f"/proc/{worker}").exists()


def test_nothing_starts_after_a_stop(make: Make) -> None:
    connector = make()
    assert connector.stop() is False
    with pytest.raises(WorkerError, match="stopped before"):
        connector.describe(stage("echo"))
    assert connector.state() == "stopped"


def test_an_idle_worker_is_stopped_but_never_during_a_call(make: Make) -> None:
    connector = make(idle_timeout_s=0.5)
    worker = pid_of(run(connector, "echo"))
    assert pid_of(run(connector, "slow", seconds=1)) == worker
    wait_for(lambda: connector.state() == "stopped")
    wait_for(lambda: not exists(worker))
    assert run(connector, "echo").cold


def test_no_idle_limit(make: Make) -> None:
    connector = make(idle_timeout_s=0)
    worker = pid_of(run(connector, "echo"))
    time.sleep(0.5)
    assert pid_of(run(connector, "echo")) == worker


# --- many callers --------------------------------------------------------------------------------------------


def test_twenty_threads_get_their_own_answers(make: Make) -> None:
    connector, dice = make(), random.Random(6)
    kinds = ["echo"] * 160 + ["fail"] * 32 + ["late"] * 8
    dice.shuffle(kinds)
    pids: set[int] = set()

    def one(job: tuple[int, str]) -> None:
        number, kind = job
        if kind == "echo":
            output = run(connector, stage("echo", 60, 60), f"query {number}")
            assert output.documents and output.documents[0].content == f"query {number}"
            pids.add(pid_of(output))
        elif kind == "fail":
            with pytest.raises(StageFailed, match=f"can't do query {number}$|can't do query {number}\n"):
                run(connector, stage("fail", 60, 60), f"query {number}")
        else:
            with pytest.raises(StageTimeout) as late:
                run(connector, stage("slow", 60, 0.2, name=f"late {number}"), seconds=60)
            assert late.value.ran_s > 0.19 or late.value.waited_s > 0.19

    with ThreadPoolExecutor(20) as pool:
        list(pool.map(one, enumerate(kinds)))
    connector.stop()
    wait_for(lambda: not any(map(exists, pids)))
