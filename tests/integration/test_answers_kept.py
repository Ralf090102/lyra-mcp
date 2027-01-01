"""Kept answers and their labels when processes are killed, and when two want to write at once."""

from __future__ import annotations

import json
import random
import shutil
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import pytest

from lyra.answers import Run, asking, kept_runs, read_run
from lyra.errors import InputError
from lyra.judging import open_judging
from tests.toy import make_home
from tests.unit.test_process import wait_for

# Asks what is left, and writes down each question before it does. The answers are made up, but always the same.
ASK = """
import sys, time
from pathlib import Path
from lyra.answers import Line, asking, open_run, plan_run
from lyra.engine import Engine
from lyra.manifest import Variant, load_manifest
from lyra.questions import Question
from lyra.results import Result

home = Path(sys.argv[1])
manifest = load_manifest(home / "projects" / "toy.toml")
with Engine(home).trial("toy") as trial:
    plans = {"baseline": trial.plan("full"), "strict": trial.plan("full", Variant(args={"rerank": {"top_k": 1}}))}
questions = [Question(f"Frage {n}: wie heißt das?", ()) for n in range(20)]
with asking(home, "toy"), (home / "asked.txt").open("a", encoding="utf-8") as asked:
    about = plan_run(home, manifest, b"", "full", plans, questions, 1, None)
    run, _ = open_run(home, "toy", about)
    for row in plans:
        for key, number in run.to_ask(row):
            print(row, key, file=asked, flush=True)
            time.sleep(0.002)
            given = [f"{row} was given {key} " + "日本語 " * 2000, "the same for all"]
            line = Line(row=row, question=key, number=number, answer=f"{row} says {key}", result=Result({}, 2, 9, {}, 1.5))
            run.write(line, given)
    print("done" if run.complete else "not complete", flush=True)
"""


def ask(home: Path) -> subprocess.Popen[str]:
    return subprocess.Popen([sys.executable, "-c", ASK, str(home)], stdout=subprocess.PIPE, encoding="utf-8")


def asked(home: Path) -> list[str]:
    file = home / "asked.txt"
    return file.read_text(encoding="utf-8").splitlines() if file.exists() else []


def files(home: Path) -> dict[str, bytes]:
    (id,) = kept_runs(home, "toy")
    return {name: (home / "answers" / "toy" / id / name).read_bytes() for name in ("results.jsonl", "given.jsonl")}


def test_a_run_that_is_killed_anywhere_ends_as_if_it_never_was(tmp_path: Path) -> None:
    """25 kills, each at a random moment, and after half of them the last line is cut as well, as by a power cut."""

    def whole(folder: str, kills: int) -> tuple[dict[str, bytes], list[str], int]:
        home, chance = make_home(tmp_path / folder), random.Random(folder)
        stops, running = sorted(chance.sample(range(1, 40), kills)), []  # the question that ran at each kill
        for stop in stops:
            process = ask(home)
            wait_for(lambda stop=stop: len(asked(home)) >= stop, 30)
            time.sleep(chance.random() * 0.006)
            process.kill()
            process.wait()
            running.append(asked(home)[-1])
            results = home / "answers" / "toy" / kept_runs(home, "toy")[0] / "results.jsonl"
            data = results.read_bytes() if results.exists() else b""
            last = data[:-1].rfind(b"\n") + 1  # without a line break at the end, the kill has torn it already
            whole_line = data.endswith(b"\n") and json.loads(data[last:])["question"]
            if chance.random() < 0.5 and whole_line == running[-1].split()[1]:
                results.write_bytes(data[: chance.randrange(last, len(data))])
        out, _ = ask(home).communicate(timeout=60)
        assert out == "done\n"
        twice = [one for one, times in Counter(asked(home)).items() for _ in range(times - 1)]
        assert not Counter(twice) - Counter(running), "only what was running at a kill is asked again"
        return files(home), asked(home), len(twice)

    with ThreadPoolExecutor(6) as pool:
        ends = list(pool.map(whole, [f"run {n}" for n in range(6)], [0, 5, 5, 5, 5, 5]))
    never_stopped, questions, _ = ends[0]
    assert len(questions) == 40 and never_stopped["results.jsonl"].count(b"\n") == 40
    for kept, _, _ in ends[1:]:
        assert kept == never_stopped
    assert sum(again for *_, again in ends) >= 5  # or the kills came where nothing was running


@contextmanager
def another(home: Path) -> Iterator[subprocess.Popen[str]]:
    """A process that holds the project's questions until it gets a line, and then lives on."""
    code = (
        "import sys; from pathlib import Path; from lyra.answers import asking\n"
        "with asking(Path(sys.argv[1]), 'toy'): print('holds', flush=True); sys.stdin.readline()\n"
        "print('let go', flush=True); sys.stdin.readline()"
    )
    pipes = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "encoding": "utf-8"}
    process = subprocess.Popen([sys.executable, "-c", code, str(home)], **pipes)  # type: ignore[call-overload]
    try:
        assert process.stdout.readline() == "holds\n"
        yield process
    finally:
        process.kill()
        process.communicate()


def test_two_processes_dont_ask_at_once(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with another(home) as first:
        began = time.monotonic()
        with pytest.raises(InputError, match="another process is asking toy's questions"), asking(home, "toy"):
            pass
        assert time.monotonic() - began < 2
        with asking(home, "other"):  # another project is free
            pass
        assert first.stdin and first.stdout
        print("", file=first.stdin, flush=True)
        assert first.stdout.readline() == "let go\n"
        began = time.monotonic()
        with asking(home, "toy"):
            assert time.monotonic() - began < 0.5 and first.poll() is None
    with another(home) as second:
        second.kill()
        second.wait()
        with asking(home, "toy"):
            pass


def test_a_mistake_while_asking_is_passed_on_and_lets_go(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    for _ in range(2):
        with pytest.raises(BlockingIOError, match="a pipe"), asking(home, "toy"):
            raise BlockingIOError("a pipe of the target")


def test_a_run_can_be_read_while_it_is_written(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    process = ask(home)
    seen = []
    while process.poll() is None:
        if ids := kept_runs(home, "toy"):
            seen.append(len(read_run(home, "toy", ids[0]).lines))
    process.communicate()
    assert seen == sorted(seen) and len(set(seen)) > 3 and seen[0] < 40


# Labels what waits in every second batch or in all, four answers at a time, and says so before each call.
JUDGE = """
import itertools, sys
from pathlib import Path
from lyra.answers import kept_runs, read_run
from lyra.judging import Label, open_judging

home, start, step = Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
judging = open_judging(read_run(home, "toy", kept_runs(home, "toy")[0]))
numbers = [number for number in judging.left if number % step == start]
print("ready", flush=True)
sys.stdin.readline()
labels = []
for shown in itertools.chain(*map(judging.show, numbers)):
    for id, answer in [(one.id, one.answer) for one in shown.answers]:
        codes = [judging.show_item(id, part).code for part in range(1, shown.parts + 1)]
        labels.append(Label(id=id, does="not_there", words=answer, parts=codes))
for call in itertools.batched(labels, 4):
    print("adds", flush=True)
    judging, _ = judging.add(call)
print("done", flush=True)
"""


@pytest.fixture
def answered(tmp_path: Path) -> Path:
    """A home with a complete run of 40 answers, that nobody has judged."""
    home = make_home(tmp_path)
    out, _ = ask(home).communicate(timeout=60)
    assert out == "done\n"
    return home


def judge(home: Path, start: int = 0, step: int = 1) -> subprocess.Popen[str]:
    pipes = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "encoding": "utf-8"}
    return subprocess.Popen([sys.executable, "-c", JUDGE, str(home), str(start), str(step)], **pipes)  # type: ignore[call-overload]


def labelled(run: Run) -> list[str]:
    """The ids of all labels in the file."""
    lines = (run.folder / "labels.jsonl").read_text("utf-8").splitlines()
    return sorted(label["id"] for line in lines for label in json.loads(line)["labels"])


def begin(process: subprocess.Popen[str]) -> None:
    assert process.stdin and process.stdout
    assert process.stdout.readline() == "ready\n"
    print("", file=process.stdin, flush=True)


def test_the_labels_of_a_call_are_all_there_or_none(answered: Path) -> None:
    chance, done = random.Random(4), [0]
    run = read_run(answered, "toy", kept_runs(answered, "toy")[0])
    batches = open_judging(run).batches
    asked = sum(map(len, batches))
    for _ in range(6):
        process = judge(answered)
        begin(process)
        for _ in range(chance.randint(1, 2)):
            process.stdout.readline()  # type: ignore[union-attr]
        time.sleep(chance.random() * 0.006)
        process.kill()
        process.communicate()
        now = open_judging(run)
        assert now.batches == batches and now.done >= done[-1]
        assert now.done % 4 == 0 or now.done == asked
        done.append(now.done)
    assert len(set(done)) > 2 and done[-1] < asked, done  # or the kills hit nothing
    process = judge(answered)
    begin(process)
    assert process.communicate(timeout=60)[0].endswith("done\n")
    end = open_judging(run)
    assert end.all_judged and end.agreement == (4, 4)
    ids = labelled(run)
    assert len(ids) == len(set(ids)) == asked == 44


def test_the_batches_are_the_same_after_a_stop(answered: Path) -> None:
    run = read_run(answered, "toy", kept_runs(answered, "toy")[0])
    assert not (run.folder / "batches.json").exists()  # the process has ended before
    copy = answered / "answers" / "toy" / "20200101-120000-copy"
    shutil.copytree(run.folder, copy)
    process = judge(answered)
    assert process.stdout and process.stdout.readline() == "ready\n"  # it has made them
    process.kill()
    process.communicate()
    there = json.loads((run.folder / "batches.json").read_text("utf-8"))["batches"]
    again = open_judging(read_run(answered, "toy", copy.name)).batches
    assert [[item.model_dump() for item in batch] for batch in again] == there


@pytest.mark.parametrize("step", [1, 2])
def test_two_judges_at_once(answered: Path, step: int) -> None:
    """Each with half of the batches, or both with all of them: then the first label counts, and each is kept once."""
    both = [judge(answered, start % step, step) for start in range(2)]
    for process in both:
        begin(process)
    for process in both:
        assert process.communicate(timeout=60)[0].endswith("done\n")
    judging = open_judging(read_run(answered, "toy", kept_runs(answered, "toy")[0]))
    assert judging.all_judged and labelled(judging.run) == sorted(
        item.id for batch in judging.batches for item in batch
    )
