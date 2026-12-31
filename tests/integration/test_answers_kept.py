"""Kept answers when processes are killed, and when two want to ask at once."""

from __future__ import annotations

import json
import random
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import pytest

from lyra.answers import asking, kept_runs, read_run
from lyra.errors import InputError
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
