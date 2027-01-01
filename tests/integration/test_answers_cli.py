"""Answers on the command line: `lyra compare` and `lyra answers`, the installed command, with real workers. The labels
come from the functions that the MCP tools will use, by a made-up judge.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from lyra.answers import kept_runs, read_run
from lyra.judging import Addition, Label, open_judging
from tests.integration.test_compare_cli import ask, home, source
from tests.integration.test_measure_toy import CAT
from tests.toy import add_citing, events
from tests.unit.test_answers import commit
from tests.unit.test_cli import INTERRUPT, LYRA, edit, environment, lyra, start
from tests.unit.test_process import exists, wait_for

__all__ = ["home"]
pytestmark = pytest.mark.timeout(240)

WAIT = '3 answers wait for a judge. Ask Claude: "Judge the answers of toy"'
UNJUDGED = "lyra: not all answers are judged yet, so right and made up don't count\n"


Judge = Callable[[str, str], Label]


def right(id: str, answer: str) -> Label:
    return Label(id=id, does="right", words=answer)


def wrong(id: str, answer: str) -> Label:
    return Label(id=id, does="wrong")


def loud_is_wrong(id: str, answer: str) -> Label:
    return (wrong if answer.isupper() else right)(id, answer)


def loud_is_made_up(id: str, answer: str) -> Label:
    more = [Addition(words=answer, serious=True)] if answer.isupper() else []
    return Label(id=id, does="right", words=answer, additions=more)


def judge(home: Path, label: Judge = right, but: int = 0) -> None:
    """Label what waits in the newest run, but for so many."""
    judging = open_judging(read_run(home, "toy", kept_runs(home, "toy")[0]))
    waiting = [one for number in judging.left for shown in judging.show(number) for one in shown.answers]
    judging.add([label(one.id, one.answer) for one in waiting[: len(waiting) - but]])


def table(text: str) -> str:
    """From the names of the columns to the line about the page, without the seconds."""
    text = re.sub(r"(?m) +([\d.]+|-)$", "", text.partition("\n\n")[2])
    return re.sub(r"(?ms)^  toy\.\w+ has never been checked.*?\n", "", text)


def cats(home: Path, count: int = 3, facts: str = "") -> None:
    """Questions that all have the same passages, of which the toy says the first one back. It is about dogs."""
    ask(home, [(f"Do cats purr or do dogs bark? {n}", (CAT,), "Cats purr") for n in range(count)])
    if facts:
        file = home / "questions" / "toy.toml"
        text = file.read_text(encoding="utf-8").replace("reference =", f'facts = ["{facts}"]\nreference =')
        file.write_text(text, encoding="utf-8")


def louder(home: Path) -> None:
    """A change of the code: every answer is in capitals."""
    edit(source(home, "answer.py"), ("answer = passages[0] if", "answer = passages[0].upper() if"))
    commit(home.parent / "toy rag")


def test_from_the_first_question_to_the_verdict(home: Path) -> None:
    cats(home, 8)
    loud = '\n[variants.loud]\nargs = { generate = { style = "loud" } }\n'
    edit(home / "projects" / "toy.toml", ("[variants.wide]", f"{loud}\n[variants.wide]"))
    first = lyra(home, "compare", "toy", "full", "--with", "loud")
    assert (first.returncode, first.stderr) == (0, "")
    assert '18 answers wait for a judge. Ask Claude: "Judge the answers of toy"' in first.stdout
    assert "made up" not in first.stdout and "went on" not in first.stdout
    judge(home, loud_is_made_up, but=1)
    assert "1 answer waits for a judge" in lyra(home, "answers", "toy").stdout
    judge(home, loud_is_made_up)
    asked = events(home)
    shown = lyra(home, "answers", "toy")
    assert events(home) == asked and (shown.returncode, shown.stderr) == (0, "")
    again = lyra(home, "compare", "toy", "full", "--with", "loud")
    assert events(home).count("generate") == asked.count("generate") == 16
    assert table(shown.stdout) == table(again.stdout) and "nothing was asked" in again.stdout.partition("\n\n")[0]
    assert "nothing was asked" not in shown.stdout and "wait" not in shown.stdout
    for part in (
        r"\n +right +made up +small",
        r"\nbaseline +8 of 8  68-100% +0 of 8  0-32% +0\b",
        r"\nloud +8 of 8  68-100% +8 of 8  68-100% +0\b",
        r"\n  right +can't tell  0 won, 0 lost  p = 1\n",
        r"\n  made up +worse       0 won, 8 lost  p = 0\.008\n",
    ):
        assert re.search(part, shown.stdout), (part, shown.stdout)
    path = shown.stdout.splitlines()[-1].removeprefix("The answers side by side: ")
    assert Path(path).is_file() and Path(path).name == "page.html" and path in again.stdout


def test_the_answers_of_a_saved_result(home: Path) -> None:
    """Its run stays, and a newer one that isn't complete is told of."""
    cats(home, facts="bark")
    assert lyra(home, "compare", "toy", "full", "--save", "old").returncode == 0
    judge(home)
    louder(home)
    lyra(home, "compare", "toy", "full")
    judge(home, wrong)
    assert re.search(r"baseline +3 of 3 +0 of 3", lyra(home, "answers", "toy").stdout.partition("facts")[2])
    old = lyra(home, "answers", "toy", "old")
    assert old.returncode == 0 and re.search(r"baseline +3 of 3 +3 of 3", old.stdout.partition("facts")[2])
    told = json.loads(lyra(home, "answers", "toy", "--json").stdout)
    answers = told["rows"][0]["answers"]
    assert told["run"]["id"] == kept_runs(home, "toy")[0] and answers["right"]["count"] == 0
    assert answers["facts"]["count"] == 3 and [one["had"] for one in answers["had_facts"].values()] == [True] * 3
    assert Path(told["run"]["page"]).parent == Path(told["run"]["folder"])
    assert "strangers" not in json.dumps(told["rows"]).lower()  # no text of an answer


def test_several_answers_and_a_fresh_start(home: Path) -> None:
    cats(home, 2)
    first = lyra(home, "compare", "toy", "full", "--runs", "3")
    assert first.returncode == 0 and events(home).count("generate") == 6
    assert lyra(home, "compare", "toy", "full", "--runs", "3").returncode == 0 and events(home).count("generate") == 6
    fresh = lyra(home, "compare", "toy", "full", "--runs", "3", "--fresh")
    assert "nothing was asked" not in fresh.stdout and events(home).count("generate") == 12
    judge(home)
    shown = lyra(home, "answers", "toy")
    assert re.search(r"\nbaseline +100% of 2 +0% of 2 ", shown.stdout), shown.stdout


# --- stopped --------------------------------------------------------------------------------------------------------


def test_ctrl_c_keeps_the_answers_and_the_same_command_goes_on(home: Path) -> None:
    cats(home, 6)
    go = (home / "go").as_posix()
    waits = (
        f'count("generate")\n        import os, time\n        if question.endswith("4") and not os.path.exists({go!r}):'
        "\n            count(f'pid {os.getpid()}')\n            time.sleep(600)"
    )
    edit(source(home, "answer.py"), ('count("generate")', waits))
    process = start([LYRA, "compare", "toy", "full"], home)
    wait_for(lambda: any(event.startswith("pid") for event in events(home)), 60)
    pids = {int(event.split()[1]) for event in events(home) if event.startswith("pid")}
    began = time.monotonic()
    process.send_signal(INTERRUPT)
    out, err = process.communicate(timeout=50)
    assert time.monotonic() - began < 10 and pids and not any(map(exists, pids))
    assert (process.returncode, out) == (130, "")
    assert err == "lyra: 4 of 6 answers are there, and the same command goes on from there\n"
    none = lyra(home, "answers", "toy")
    assert (none.returncode, none.stdout) == (2, "") and "4 of 6 answers" in none.stderr
    (home / "go").touch()
    done = lyra(home, "compare", "toy", "full")
    assert done.returncode == 0 and re.search(r"went on with the run of \S+: 4 of 6 answers were there", done.stdout)
    assert events(home).count("generate") == 5 + 2


def test_an_unfinished_run_doesnt_hide_the_complete_one(home: Path) -> None:
    cats(home)
    lyra(home, "compare", "toy", "full")
    louder(home)
    lyra(home, "compare", "toy", "full")
    complete, later = kept_runs(home, "toy")[0], home / "answers" / "toy" / "20991231-120000-late"
    shutil.copytree(home / "answers" / "toy" / complete, later)
    about = json.loads((later / "run.json").read_text(encoding="utf-8")) | {"id": later.name}
    (later / "run.json").write_text(json.dumps(about), encoding="utf-8")
    lines = (later / "results.jsonl").read_text(encoding="utf-8").splitlines(keepends=True)
    (later / "results.jsonl").write_text(lines[0], encoding="utf-8")
    shown = lyra(home, "answers", "toy")
    assert shown.returncode == 0 and "3 answers wait" in shown.stdout, shown.stdout
    assert re.search(
        r"a newer run, of [\d: -]+, isn't complete: it has 1 of 3 answers", shown.stdout.partition("\n\n")[0]
    )
    assert json.loads(lyra(home, "answers", "toy", "--json").stdout)["run"]["id"] == complete


def test_a_saved_result_of_a_run_that_was_stopped(home: Path) -> None:
    """Saved over MCP, whose comparison can run out of time once the project as it is is done."""
    cats(home)
    assert lyra(home, "compare", "toy", "full", "--with", "wide", "--save", "then").returncode == 0
    [run] = (home / "answers" / "toy").glob("*/run.json")
    lines = (run.parent / "results.jsonl").read_text(encoding="utf-8").splitlines(keepends=True)
    (run.parent / "results.jsonl").write_text("".join(lines[:4]), encoding="utf-8")
    (run.parent / "batches.json").unlink()
    shown = lyra(home, "answers", "toy", "then").stdout
    assert "  it was stopped after 4 of 6 answers. They are kept, and the same comparison goes on from there" in shown
    assert "for a judge" not in shown and not (run.parent / "batches.json").exists()  # nobody would be given any


# --- exit codes -----------------------------------------------------------------------------------------------------


def both(home: Path, *args: str, code: int, against: bool = True, err: str = "") -> str:
    """The run is complete, so `compare` asks nothing, and `answers` has to say the same and leave with the same code."""
    asked = events(home)
    compared = lyra(home, "compare", "toy", "full", *(["--against", "old"] if against else []), *args)
    assert events(home) == asked, "something was asked"
    shown = lyra(home, "answers", "toy", *args)
    assert (compared.returncode, compared.stderr) == (code, err), compared.stdout + compared.stderr
    assert (shown.returncode, shown.stderr) == (code, err), shown.stdout + shown.stderr
    assert table(shown.stdout) == table(compared.stdout)
    return shown.stdout


def test_codes_without_a_saved_result(home: Path) -> None:
    cats(home)
    lyra(home, "compare", "toy", "full")
    assert WAIT in both(home, code=0, against=False)
    judge(home, wrong)
    both(home, code=0, against=False)
    for command in ("compare", "answers"):
        done = lyra(home, command, "toy", *["full"] * (command == "compare"), "--allow-lost", "1")
        assert done.returncode == 2 and "--allow-lost" in done.stderr and "--against" in done.stderr, done.stderr


def test_a_failed_question_is_1(home: Path) -> None:
    cats(home)
    fails = (
        'count("evaluate")\n    if len(open(__import__("os").environ["TOY_COUNTER"]).read().split("evaluate")) == 3:\n'
    )
    edit(source(home, "answer.py"), ('count("evaluate")', f'{fails}        raise RuntimeError("no judge today")'))
    first = lyra(home, "compare", "toy", "full")
    assert first.returncode == 1 and "no judge today" in first.stdout
    shown = lyra(home, "answers", "toy")
    assert shown.returncode == 1 and "no judge today" in shown.stdout and "2 answers wait" in shown.stdout


def test_answers_count_as_soon_as_all_are_judged(home: Path) -> None:
    cats(home, 8)
    lyra(home, "compare", "toy", "full", "--save", "old")
    louder(home)
    assert lyra(home, "compare", "toy", "full", "--against", "old").stderr == UNJUDGED
    both(home, code=0, err=UNJUDGED)
    judge(home, loud_is_wrong, but=1)
    both(home, code=0, err=UNJUDGED)
    judge(home, loud_is_wrong)
    said = both(home, code=1)
    assert re.search(r"\n  right +worse +0 won, 8 lost", said) and re.search(r"\n  found +can't tell", said)


def test_made_up_answers_count_too(home: Path) -> None:
    cats(home, 8)
    lyra(home, "compare", "toy", "full", "--save", "old")
    louder(home)
    lyra(home, "compare", "toy", "full", "--against", "old")
    judge(home, loud_is_made_up)
    assert re.search(r"\n  made up +worse +0 won, 8 lost", both(home, code=1))


def test_lost_facts_count_as_lost_documents_do(home: Path) -> None:
    """No judge is needed for it. One of the questions has lost its document as well, and is one lost question."""
    cats(home, 3, facts="bark")
    lyra(home, "compare", "toy", "full", "--save", "old")
    edit(
        source(home, "answer.py"),
        ("answer = passages[0] if", 'answer = "I can\'t say." if question[-1] in "01" else passages[0] if'),
    )
    commit(home.parent / "toy rag")
    lyra(home, "compare", "toy", "full", "--against", "old")
    said = both(home, code=1, err=UNJUDGED)
    assert said.partition("\nmissed by")[0].count("the answer lacks its facts") == 2 and re.search(
        r"\nnow +1 of 3", said.partition("facts")[2]
    )
    both(home, "--allow-lost", "1", code=1, err=UNJUDGED)
    both(home, "--allow-lost", "2", code=0, err=UNJUDGED)


def test_a_question_that_lost_its_document_and_its_facts_is_one(home: Path) -> None:
    cats(home, 3, facts="bark")
    lyra(home, "compare", "toy", "full", "--save", "old")
    edit(
        source(home),
        (
            '        count("query")\n',
            '        count("query")\n        if query_text[-1] in "01":\n            return []\n',
        ),
    )
    commit(home.parent / "toy rag")
    lyra(home, "compare", "toy", "full", "--against", "old")
    both(home, "--allow-lost", "1", code=1, err=UNJUDGED)
    both(home, "--allow-lost", "2", code=0, err=UNJUDGED)


def test_facts_that_nobody_can_know_any_more_are_lost(home: Path) -> None:
    cats(home, 3, facts="purr")  # not reranked, the first passage is the one about cats
    manifest = home / "projects" / "toy.toml"
    edit(manifest, ("[pipelines.write]", '[pipelines.say]\nsteps = ["retrieve", "generate"]\n\n[pipelines.write]'))
    first = lyra(home, "compare", "toy", "say", "--save", "old")
    assert first.stdout.splitlines()[2].split() == ["found", "rank", "characters", "facts", "seconds"]  # in one table
    for allowed, code in (("2", 1), ("3", 0)):
        done = lyra(home, "compare", "toy", "query", "--against", "old", "--allow-lost", allowed)
        assert done.returncode == code and "`now` has no `facts`, which `before` has" in done.stdout, done.stdout


def test_nothing_but_answers_to_compare(home: Path) -> None:
    """Without a document step and a score, a run is no pass until its answers are judged."""
    cats(home)
    add_citing(home)
    edit(home / "projects" / "toy.toml", ('steps = ["generate"]', 'steps = ["cite"]'))
    lyra(home, "compare", "toy", "write", "--save", "old")
    louder(home)
    first = lyra(home, "compare", "toy", "write", "--against", "old")
    assert first.returncode == 1 and first.stderr == UNJUDGED
    judge(home)
    assert lyra(home, "compare", "toy", "write", "--against", "old").returncode == 0
    assert lyra(home, "answers", "toy").returncode == 0


def test_facts_alone_can_pass(home: Path) -> None:
    cats(home, 3, facts="bark")
    edit(
        home / "projects" / "toy.toml",
        ('input = { query = "query", documents = "documents" }', 'input = { query = "query" }'),
    )
    edit(source(home, "answer.py"), ('else "I don\'t know."', 'else "They bark."'))
    lyra(home, "compare", "toy", "write", "--save", "old")
    done = lyra(home, "compare", "toy", "write", "--against", "old")
    assert done.returncode == 0, done.stdout + done.stderr


def test_what_there_is_no_run_of(home: Path) -> None:
    cats(home)
    none = lyra(home, "answers", "toy")
    assert (
        (none.returncode, none.stdout) == (2, "")
        and "no answers of toy" in none.stderr
        and "lyra compare toy" in none.stderr
    )
    lyra(home, "compare", "toy", "query", "--save", "documents")
    lyra(home, "compare", "toy", "full", "--save", "old")
    shutil.rmtree(home / "answers" / "toy")
    for args, part in [
        (["toy", "old"], "is gone"),
        (["toy", "documents"], "no step that answers"),
        (["toy", "older"], "unknown saved result 'older'. Known: documents, old"),
        (["tyo"], "unknown project 'tyo'. Known: toy"),
    ]:
        done = lyra(home, "answers", *args)
        assert (done.returncode, done.stdout) == (2, "") and part in done.stderr, (args, done.stderr)
    for runs in ("0", "11", "x"):
        done = lyra(home, "compare", "toy", "full", "--runs", runs)
        assert (done.returncode, done.stdout) == (2, "") and "runs" in done.stderr and runs in done.stderr, done.stderr
    assert "no step of kind generate" in lyra(home, "compare", "toy", "query", "--runs", "2").stderr


# --- how it looks ---------------------------------------------------------------------------------------------------


def test_no_line_of_a_table_is_wider_than_80(home: Path) -> None:
    cats(home, 12, facts="purr")
    name = "a_name_of_twenty_sig"
    edit(home / "projects" / "toy.toml", ("[variants.wide]", f"[variants.{name}]"))
    ask_more = home / "questions" / "toy.toml"
    more = "".join(f'\n[[questions]]\nquery = "xyzzy {n}"\nexpect = []\nreference = "x"\n' for n in range(10))
    ask_more.write_text(ask_more.read_text(encoding="utf-8") + more, encoding="utf-8")
    lyra(home, "compare", "toy", "full", "--with", name)
    judge(home, loud_is_made_up)
    shown = lyra(home, "answers", "toy").stdout
    assert table(shown) == table(lyra(home, "compare", "toy", "full", "--with", name).stdout)
    lines = shown.partition("\n\n")[2].partition(f"\n{name} against baseline")[0].splitlines()
    assert max(map(len, lines)) <= 80, shown
    heads = [line.split() for line in lines if line.startswith("  ")]
    assert len([line for line in lines if line.startswith(name)]) == len(heads)
    text = " ".join(word for head in heads for word in head)
    assert "facts right made up small not there" in text and len(heads) >= 3, text
    assert text.startswith("found") and text.endswith("seconds")
    # What there is to say of the answers begins a table, also where a column of it would fit into the one before.
    edit(home / "projects" / "toy.toml", (f"[variants.{name}]", "[variants.twelve_signs]"))
    edit(
        home / "projects" / "toy.toml",
        ("[pipelines.write]", '[pipelines.say]\nsteps = ["retrieve", "generate"]\n\n[pipelines.write]'),
    )
    edit(home / "projects" / "toy.toml", ("k = 1 }, rerank = { top_k = 1 }", "k = 1 }"))
    lyra(home, "compare", "toy", "say", "--with", "twelve_signs")
    judge(home)
    lines = lyra(home, "answers", "toy").stdout.splitlines()
    assert "characters" in lines[2] and "facts" not in lines[2] and lines[6].split()[0] == "facts", lines


def test_a_pipe_of_an_old_windows_gets_it_too(home: Path) -> None:
    cats(home)
    edit(source(home, "answer.py"), ("answer = passages[0] if", 'answer = "\U0001f4a9 漢字 purr" if'))
    lyra(home, "compare", "toy", "full")
    judge(home, wrong)
    env = environment(home) | {"PYTHONIOENCODING": "cp1252"}
    for args in (["compare", "toy", "full"], ["answers", "toy"]):
        done = subprocess.run([LYRA, *args], env=env, capture_output=True, stdin=subprocess.DEVNULL)
        assert done.returncode == 0 and b"Traceback" not in done.stderr, done


def test_the_help_says_what_is_kept(home: Path) -> None:
    for command in ("compare", "answers"):
        said = " ".join(lyra(home, command, "--help").stdout.split())
        assert "answers/<project>" in said and "texts of your documents" in said, said
