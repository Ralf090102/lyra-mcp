"""`lyra compare`, the installed command, on the toy project with real workers."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from lyra.questions import read_questions
from tests.integration.test_measure_toy import CAT, SET
from tests.toy import TOY_ROOT, events, make_home
from tests.unit.test_cli import INTERRUPT, LYRA, edit, environment, lyra, start
from tests.unit.test_answers import commit
from tests.unit.test_process import exists, wait_for
from tests.unit.test_scan import git

pytestmark = pytest.mark.timeout(240)  # some run the command four times, and every run starts a worker

MORE = """
[stages.find]
kind = "retrieve"
call = "toy.process:find"
input = { query = "query" }

[pipelines.find]
steps = ["find"]

[pipelines.judge]
steps = ["generate", "evaluate"]

[pipelines.write]
steps = ["generate"]

[variants.wide]
args = { retrieve = { k = 1 }, rerank = { top_k = 1 } }

[variants.slow]
args = { find = { wait_for = "never" } }
"""


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """The toy, as a repository that a test may change, with the twelve questions of `test_measure_toy.py`."""
    root = tmp_path / "toy rag"
    shutil.copytree(TOY_ROOT, root, ignore=shutil.ignore_patterns("__pycache__"))
    git(root, "init", "-q")
    git(root, "add", ".")
    commit(root)
    home = make_home(tmp_path, root)
    manifest = home / "projects" / "toy.toml"
    manifest.write_text(manifest.read_text(encoding="utf-8") + MORE, encoding="utf-8")
    ask(home, SET)
    return home


def quoted(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def ask(home: Path, questions: list[tuple[str, tuple[str, ...], str]]) -> None:
    file = home / "questions" / "toy.toml"
    file.parent.mkdir(exist_ok=True)
    tables = [
        f"[[questions]]\nquery = {quoted(query)}\nexpect = {quoted(quotes)}\nreference = {quoted(reference)}\n"
        for query, quotes, reference in questions
    ]
    file.write_text("schema = 1\n" + "\n".join(tables), encoding="utf-8")


def source(home: Path, name: str = "search.py") -> Path:
    return home.parent / "toy rag" / "toy" / name


def shape(text: str) -> str:
    """The output with its times, which differ from run to run, replaced."""
    text = re.sub(r"(?m)^((?:baseline|wide) .*?) +[\d.]+$", r"\1  #", text)
    return re.sub(r" +seconds\n", "  seconds\n", text)


def test_what_a_person_sees(home: Path) -> None:
    done = lyra(home, "compare", "toy", "query", "--with", "wide")
    assert (done.returncode, done.stderr) == (0, "")
    # The numbers are those of the toy's own functions, called without Lyra. p: three ranks changed, all for the better,
    # and two of the eight ways to give them signs are as far from zero.
    assert (
        shape(done.stdout)
        == """\
toy, pipeline query: 8 questions with an answer, 4 without

          found            after retrieve  silent  rank  characters  seconds
baseline  8 of 8  68-100%               8  2 of 4  0.81         429  #
wide      8 of 8  68-100%               8  2 of 4  1.00         328  #

wide against baseline
  found   can't tell  0 won, 0 lost  p = 1
  silent  can't tell  0 won, 0 lost  p = 1
  rank    can't tell                 p = 0.25

Notes
  toy.retrieve has never been checked, so the shape of its result was detected. `lyra check toy` proves and records it
  toy.rerank has never been checked, so the shape of its result was detected. `lyra check toy` proves and records it
  the document list is empty, so its shape is unproven
"""
    )


def test_a_table_with_two_document_steps_fits_into_80_columns(home: Path) -> None:
    edit(home / "projects" / "toy.toml", ("[variants.wide]", "[variants.eight888]"))
    answered = [(f"Do cats purr or do dogs bark? {n}", ("a purr can also calm a cat",), "x") for n in range(80)]
    ask(home, [*answered, *((f"xyzzy{n}", (), "y") for n in range(20))])
    done = lyra(home, "compare", "toy", "query", "--with", "eight888")
    assert done.returncode == 0
    head, *rows = done.stdout.splitlines()[2:5]
    assert [row.split()[0] for row in rows] == ["baseline", "eight888"] and "80 of 80  95-100%" in rows[0]
    assert max(map(len, [head, *rows])) == 80


def test_long_lists_and_long_questions_are_cut(home: Path) -> None:
    long = "why " * 30
    ask(home, [(f"{n} {long}", ("not in any passage",), "x") for n in range(32)])
    done = lyra(home, "compare", "toy", "query")
    missed = done.stdout.partition("missed by baseline\n")[2].partition("\n\n")[0].splitlines()
    assert len(missed) == 21 and missed[-1] == "  and 12 more"
    assert missed[0] == "  " + f"0 {long}"[:80] + "\u2026   retrieve never found it"


def test_the_missed_questions_are_listed_without_a_variant(home: Path) -> None:
    edit(source(home), ("Fish sleep with their eyes open.", "Fish sleep."))
    done = lyra(home, "compare", "toy", "query")
    assert done.returncode == 0
    missed = done.stdout.partition("missed by baseline\n")[2]
    assert "  Do fish sleep with their eyes open?   retrieve never found it\n" in missed
    assert "  How do whales breathe?" not in missed and "not silent" in missed


def test_the_numbers_are_those_of_the_json(home: Path) -> None:
    table = lyra(home, "compare", "toy", "query", "--with", "wide")
    done = lyra(home, "compare", "toy", "query", "--with", "wide", "--json")
    assert (done.returncode, done.stderr) == (0, "")
    told = json.loads(done.stdout)
    assert (told["project"], told["pipeline"], told["answerable"], told["unanswerable"]) == ("toy", "query", 8, 4)
    assert [row["name"] for row in told["rows"]] == ["baseline", "wide"]
    for row in told["rows"]:
        [line] = [line for line in table.stdout.splitlines() if line.startswith(row["name"].ljust(10))]
        found, silent = row["found"], row["silent"]
        for part in (
            f"{found['count']} of {found['of']}",
            f"{silent['count']} of {silent['of']}",
            f" {row['found_after']['retrieve']} ",
            f" {row['rank']:.2f} ",
            f" {row['characters']:.0f} ",
        ):
            assert part in line, (part, line)


def test_a_saved_result_guards_against_a_change(home: Path) -> None:
    saved = lyra(home, "compare", "toy", "query", "--save", "before")
    assert saved.returncode == 0 and "Saved as before" in saved.stdout
    same = lyra(home, "compare", "toy", "query", "--against", "before")
    assert same.returncode == 0, same.stdout
    edit(source(home), ("Fish sleep with their eyes open.", "Fish sleep."))
    worse = lyra(home, "compare", "toy", "query", "--against", "before", "--with", "wide")
    assert worse.returncode == 1
    assert "\nbefore: the saved result before\n" in worse.stdout
    for row in ("now", "wide"):
        part = worse.stdout.partition(f"\n{row} against before\n")[2].partition("\n\n  lost  ")[2]
        assert part.startswith("Do fish sleep with their eyes open?   retrieve never found it\n")
        assert f"\n  {row}: found: 1 question changed, and was lost" in worse.stdout
    allowed = lyra(home, "compare", "toy", "query", "--against", "before", "--allow-lost", "1")
    assert allowed.returncode == 0 and "lost  Do fish sleep" in allowed.stdout


def test_scores_that_get_clearly_worse_fail(home: Path) -> None:
    ask(home, [(f"question number {n}", (), "I don't know") for n in range(10)])
    assert lyra(home, "compare", "toy", "judge", "--save", "before").returncode == 0
    same = lyra(home, "compare", "toy", "judge", "--against", "before")
    assert same.returncode == 0 and "found" not in same.stdout
    edit(source(home, "answer.py"), ("I don't know.", "No idea."))
    worse = lyra(home, "compare", "toy", "judge", "--against", "before")
    assert worse.returncode == 1 and re.search(r"overlap +worse +p = 0\.002", worse.stdout), worse.stdout


def test_scores_count_beside_documents_too(home: Path) -> None:
    """With the same documents, a worse or a missing score has to end with 1 as well."""
    judged = [(f"Do cats purr or do dogs bark? {n}", (CAT,), "Dogs bark at strangers") for n in range(10)]
    ask(home, judged)
    assert lyra(home, "compare", "toy", "full", "--save", "before").returncode == 0
    same = lyra(home, "compare", "toy", "full", "--against", "before")
    assert same.returncode == 0, same.stdout
    answers = source(home, "answer.py")
    original = answers.read_text(encoding="utf-8")
    edit(answers, ("answer = passages[0] if", 'answer = "No idea." if'))
    worse = lyra(home, "compare", "toy", "full", "--against", "before")
    assert re.search(r"found +can't tell +0 won, 0 lost", worse.stdout), worse.stdout
    assert re.search(r"overlap +worse", worse.stdout) and worse.returncode == 1, worse.stdout
    answers.write_text(original, encoding="utf-8")
    edit(answers, ('"overlap": len', '"overlap": None if once() else len'))
    edit(
        answers,
        ("def evaluate(", "def once(seen=[]):\n    seen.append(1)\n    return len(seen) == 1\n\n\ndef evaluate("),
    )
    gone = lyra(home, "compare", "toy", "full", "--against", "before")
    assert "overlap: 1 question is left out" in gone.stdout and gone.returncode == 1, gone.stdout
    assert lyra(home, "compare", "toy", "full", "--against", "before", "--allow-lost", "1").returncode == 0


def test_a_right_document_further_down_is_no_failure(home: Path) -> None:
    ask(home, [(f"Do cats purr or do dogs bark? {n}", (CAT,), "x") for n in range(10)])
    shorter_first = 'key=lambda result: len(result["content"]))'
    edit(source(home), (shorter_first, 'key=lambda result: -len(result["content"]))'))
    assert lyra(home, "compare", "toy", "query", "--save", "before").returncode == 0
    edit(source(home), ('key=lambda result: -len(result["content"]))', shorter_first))
    done = lyra(home, "compare", "toy", "query", "--against", "before")
    assert re.search(r"rank +worse", done.stdout) and done.returncode == 0, done.stdout


def test_a_variant_that_changes_nothing_and_a_score_of_which_lower_is_better(home: Path) -> None:
    manifest = home / "projects" / "toy.toml"
    edit(manifest, ("args = { retrieve = { k = 1 }, rerank = { top_k = 1 } }", "args = { retrieve = { k = 3 } }"))
    same = lyra(home, "compare", "toy", "query", "--with", "wide")
    assert "it gave the same result as baseline for all 12 questions" in same.stdout, same.stdout
    assert lyra(home, "compare", "toy", "query", "--save", "old").returncode == 0
    assert "the same result" not in lyra(home, "compare", "toy", "query", "--against", "old").stdout
    edit(
        manifest, ('call = "toy.answer:evaluate"', 'call = "toy.answer:evaluate"\nlower_is_better = ["context_chars"]')
    )
    edit(manifest, ("args = { retrieve = { k = 3 } }", "args = { rerank = { top_k = 1 } }"))
    done = lyra(home, "compare", "toy", "full", "--with", "wide")
    head, *_ = done.stdout.splitlines()[2:]
    assert "  overlap  context_chars (lower is better)  seconds" in head, done.stdout
    assert re.search(r"\n  context_chars \(lower is better\) +(better|can't tell) ", done.stdout), done.stdout
    assert json.loads(lyra(home, "compare", "toy", "full", "--json").stdout)["lower_is_better"] == ["context_chars"]


def test_a_score_that_is_gone_fails(home: Path) -> None:
    ask(home, [("a question", (), "I don't know")])
    assert lyra(home, "compare", "toy", "judge", "--save", "before").returncode == 0
    edit(source(home, "answer.py"), ('"overlap":', '"overlapping":'))
    gone = lyra(home, "compare", "toy", "judge", "--against", "before")
    assert gone.returncode == 1 and "`now` has no `overlap`, which `before` has" in gone.stdout, gone.stdout


def test_a_score_that_is_gone_for_some_questions_counts_them_as_lost(home: Path) -> None:
    ask(home, [(f"question number {n}", (), f"I don't know {n}") for n in range(5)])
    edit(source(home, "answer.py"), ('"judge": "toy"', '"judge": "toy", "third": 1'))
    assert lyra(home, "compare", "toy", "judge", "--save", "before").returncode == 0
    edit(source(home, "answer.py"), ('"overlap": len', '"overlap": None if reference[-1] in "012" else len'))
    gone = lyra(home, "compare", "toy", "judge", "--against", "before")
    assert gone.returncode == 1 and "overlap: 3 questions are left out of the comparison" in gone.stdout, gone.stdout
    assert lyra(home, "compare", "toy", "judge", "--against", "before", "--allow-lost", "2").returncode == 1
    assert lyra(home, "compare", "toy", "judge", "--against", "before", "--allow-lost", "3").returncode == 0
    edit(
        source(home, "answer.py"), ('"context_chars": seen', '"context_chars": None if reference[-1] in "23" else seen')
    )
    assert lyra(home, "compare", "toy", "judge", "--against", "before", "--allow-lost", "3").returncode == 1
    last = lyra(home, "compare", "toy", "judge", "--against", "before", "--allow-lost", "4")
    assert last.returncode == 0, last.stdout + last.stderr


def test_nothing_to_judge_by_is_no_pass(home: Path) -> None:
    assert lyra(home, "compare", "toy", "write", "--save", "before").returncode == 0
    done = lyra(home, "compare", "toy", "write", "--against", "before")
    assert done.returncode == 1 and "there is nothing to judge by" in done.stdout


def test_a_new_question_isnt_left_out_of_what_is_saved(home: Path) -> None:
    ask(home, SET[:5])
    assert lyra(home, "compare", "toy", "query", "--save", "old").returncode == 0
    ask(home, SET)
    before = events(home)
    both = lyra(home, "compare", "toy", "query", "--against", "old", "--save", "new")
    assert both.returncode == 2 and events(home) == before
    assert "'old' has 5 of the 12 questions" in both.stderr and "`new`" in both.stderr
    assert lyra(home, "compare", "toy", "query", "--against", "old").returncode == 0


def test_a_question_that_the_pipeline_cant_be_asked_doesnt_stop_a_save(home: Path) -> None:
    assert lyra(home, "check", "toy").returncode == 0  # so it is known what evaluate needs
    file = home / "questions" / "toy.toml"
    more = '\n[[questions]]\nquery = "no reference"\nexpect = []\n'
    file.write_text(file.read_text(encoding="utf-8") + more, encoding="utf-8")
    first = lyra(home, "compare", "toy", "judge", "--save", "old")
    assert first.returncode == 0 and "1 question skipped for lack of a `reference`" in first.stdout, first.stdout
    both = lyra(home, "compare", "toy", "judge", "--against", "old", "--save", "new")
    assert both.returncode == 0 and "Saved as new" in both.stdout, both.stderr
    # `query` can be asked it, whatever a variant needs.
    ask(home, SET)
    assert lyra(home, "compare", "toy", "query", "--save", "short").returncode == 0
    file.write_text(file.read_text(encoding="utf-8") + more, encoding="utf-8")
    manifest = home / "projects" / "toy.toml"
    judged = '\n[variants.judged]\npipeline = "judge"\n'
    manifest.write_text(manifest.read_text(encoding="utf-8") + judged, encoding="utf-8")
    asked = lyra(home, "compare", "toy", "query", "--with", "judged", "--against", "short", "--save", "third")
    assert asked.returncode == 2 and "'short' has 12 of the 13 questions" in asked.stderr, asked.stdout
    before = events(home)
    asked = lyra(home, "compare", "toy", "query", "--with", "judged", "--save", "third")
    assert asked.returncode == 2 and events(home) == before, asked.stdout
    assert "`third` would lack 1 of the 13 questions" in asked.stderr and "judged" in asked.stderr, asked.stderr
    assert not (home / "results" / "toy" / "third.json").exists()
    assert lyra(home, "compare", "toy", "query", "--with", "judged").returncode == 0


def test_a_question_that_ends_in_an_error(home: Path) -> None:
    edit(
        source(home),
        (
            '        count("query")\n',
            '        count("query")\n        if "xyzzy" in query_text:\n            raise RuntimeError("no such word")\n',
        ),
    )
    done = lyra(home, "compare", "toy", "query", "--with", "wide")
    assert done.returncode == 1
    assert '"xyzzy": retrieve: RuntimeError during call: no such word' in done.stdout and "1 question" in done.stdout
    assert lyra(home, "compare", "toy", "query", "--save", "it").returncode == 1
    assert not (home / "results").exists()


def test_a_baseline_that_cant_run_at_all(home: Path) -> None:
    edit(source(home), ('        count("query")\n', '        raise RuntimeError("the index is gone")\n'))
    done = lyra(home, "compare", "toy", "query")
    assert done.returncode == 1 and done.stdout == "" and "RuntimeError during call: the index is gone" in done.stderr


def test_what_cant_be_run(home: Path) -> None:
    lyra(home, "compare", "toy", "query", "--save", "old")
    before = events(home)
    for args, expected in [
        (["toy", "query", "--with", "wde"], ["unknown variant 'wde'. Known: wide, slow"]),
        (["toy", "qery"], ["unknown pipeline 'qery'. Known: query, full, find, judge, write"]),
        (["tyo", "query"], ["unknown project 'tyo'. Known: toy"]),
        (["toy"], ["several pipelines", "query, full, find", "Name one"]),
        (["toy", "query", "--against", "older"], ["unknown saved result 'older'. Known: old"]),
        (["toy", "query", "--save", "old"], ["there is a saved result 'old' already", "--replace"]),
        (["toy", "query", "--save", "../old"], ["lower-case letters"]),
        (
            ["toy", "query", "--save", "old", "--against", "old", "--replace"],
            ["'old' is what this run is compared with"],
        ),
        (["toy", "query", "--replace"], ["--replace", "--save"]),
        (["toy", "query", "--allow-lost", "1"], ["--allow-lost", "--against"]),
        (["toy", "query", "--against", "old", "--allow-lost", "-1"], ["--allow-lost"]),
    ]:
        done = lyra(home, "compare", *args)
        assert (done.returncode, done.stdout) == (2, ""), (args, done)
        assert all(part in done.stderr for part in expected), (args, done.stderr)
    assert events(home) == before  # no process was started


def test_without_questions_it_shows_how_to_write_them(home: Path) -> None:
    file = home / "questions" / "toy.toml"
    file.unlink()
    done = lyra(home, "compare", "toy", "query")
    assert done.returncode == 2 and str(file) in done.stderr and events(home) == []
    example = done.stderr[done.stderr.index("schema = 1") :]
    file.write_text(example, encoding="utf-8")
    first, second = read_questions(file)
    assert first.answerable and not second.answerable
    file.write_text("schema = 1\n[[questions]]\n", encoding="utf-8")
    broken = lyra(home, "compare", "toy", "query")
    assert broken.returncode == 2 and "toy.toml" in broken.stderr and "query" in broken.stderr


def test_a_name_can_be_replaced(home: Path) -> None:
    for more in ([], ["--replace", "--json"]):
        done = lyra(home, "compare", "toy", "query", "--save", "main", *more)
        assert done.returncode == 0 and (home / "results" / "toy" / "main.json").is_file()
    assert json.loads(done.stdout)["project"] == "toy"  # and nothing about the saving
    (home / "results" / "toy" / "main.json").unlink()
    (home / "results" / "toy").rmdir()
    (home / "results" / "toy").touch()  # a file in the folder's place
    done = lyra(home, "compare", "toy", "query", "--save", "main")
    assert done.returncode == 1 and "can't be written" in done.stderr
    assert "baseline" in done.stdout and "Saved" not in done.stdout  # what was measured isn't lost


def test_ctrl_c_during_the_second_variant(home: Path) -> None:
    edit(home / "projects" / "toy.toml", ('"never"', json.dumps((home / "never").as_posix())))
    process = start([LYRA, "compare", "toy", "find", "--with", "slow"], home)
    wait_for(lambda: len([event for event in events(home) if event.startswith("find")]) == 13, 30)
    began = time.monotonic()
    process.send_signal(INTERRUPT)
    out, err = process.communicate(timeout=50)
    assert (process.returncode, out, err) == (130, "", "") and time.monotonic() - began < 10
    pids = {int(event.split()[1]) for event in events(home) if event.startswith("find")}
    assert pids and not any(map(exists, pids))


def test_odd_questions_are_printed_safely(home: Path) -> None:
    odd = "Sleep \N{PILE OF POO} 漢字 \x1b[31mmañana?"
    ask(home, [(odd, ("not in any passage",), "x"), ("xyzzy", (), "y")])
    env = environment(home) | {"PYTHONIOENCODING": "cp1252"}
    done = subprocess.run([LYRA, "compare", "toy", "query"], env=env, capture_output=True, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, done
    text = done.stdout.decode("utf-8")
    assert "\N{PILE OF POO}" in text and "mañana?" in text and "漢字" in text and "\x1b" not in text
    half = "raise RuntimeError('half \\ud83d \\x1b[31m pair')"
    edit(
        source(home),
        (
            '        count("query")\n',
            f'        count("query")\n        if "xyzzy" in query_text:\n            {half}\n',
        ),
    )
    failed = subprocess.run([LYRA, "compare", "toy", "query"], env=env, capture_output=True, stdin=subprocess.DEVNULL)
    assert failed.returncode == 1 and b"\x1b" not in failed.stdout and b"pair" in failed.stdout
    told = lyra(home, "compare", "toy", "query", "--json")
    assert "half" in json.loads(told.stdout)["rows"][0]["error"]


@pytest.mark.skipif(sys.platform == "win32", reason="there is no pseudo terminal to give it")
def test_progress_is_for_terminals(home: Path) -> None:
    import pty

    ours, theirs = pty.openpty()
    process = subprocess.Popen(
        [LYRA, "compare", "toy", "query", "--with", "wide"],
        env=environment(home),
        stdout=subprocess.PIPE,
        stderr=theirs,
    )
    os.close(theirs)
    seen = b""
    while True:
        try:
            piece = os.read(ours, 1000)
        except OSError:  # how Linux tells that the other side is closed
            break
        if not piece:
            break
        seen += piece
    out, _ = process.communicate(timeout=50)
    os.close(ours)
    text = seen.decode()
    assert "\rbaseline 1 of 12" in text and "\rwide 12 of 12" in text and "\n" not in text
    assert text.rstrip(" ").endswith("\r") or not text.rpartition("\r")[2].strip()  # and it is wiped at the end
    assert b" of 12" not in out


def test_a_check_counts_the_questions(home: Path) -> None:
    done = lyra(home, "check", "toy", "--signatures")
    assert "toy: 12 questions, 4 of them without an answer" in done.stdout and done.returncode == 0
    (home / "questions" / "toy.toml").write_text("schema = 1\n[[questions]]\n", encoding="utf-8")
    broken = lyra(home, "check", "toy", "--signatures")
    assert broken.returncode == 1 and "1 failed" in broken.stdout and "toy.toml" in broken.stdout
