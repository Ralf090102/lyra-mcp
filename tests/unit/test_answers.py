"""Kept answers on disk, through the functions `measure` calls. No target runs here: what a question gave is made up.

That a run survives a process that is killed, and that two processes don't ask at once, is in
`tests/integration/test_answers_kept.py`.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest

from lyra.answers import Line, Run, clear_up, kept_runs, newest_complete, open_run, plan_run, read_run
from lyra.engine import Engine
from lyra.errors import InputError
from lyra.judging import Judging, Label, close_run, open_judging
from lyra.manifest import Variant, load_manifest
from lyra.questions import Question
from lyra.results import Result, Saved, load
from tests.toy import TOY_ROOT, make_home
from tests.unit.test_engine import Fakes, edit
from tests.unit.test_scan import git

QUESTIONS = [
    Question("Do cats purr?", ("a purr can also calm",), "Yes"),
    Question("Wie heißt das?", ("Käse und Brot",)),
    Question("What is missing?", ()),
]
KEYS = [question.key for question in QUESTIONS]
STRICT = {"strict": Variant(args={"rerank": {"top_k": 1}})}
CAT, CHEESE = "[From: cat.txt]\r\nCats purr.\n\n", "[Von: Käse.pdf] 日本語 \u2028 end"


@pytest.fixture
def home(tmp_path: Path) -> Path:
    return make_home(tmp_path)


def opened(
    home: Path,
    variants: dict[str, Variant] = STRICT,
    questions: list[Question] = QUESTIONS,
    runs: int = 1,
    fresh: bool = False,
    before: Saved | None = None,
    judged: Callable[[Run], bool] = lambda run: True,
) -> tuple[Run, list[str]]:
    """What `measure` does before it asks, for the pipeline `full` and these variants of it."""
    manifest = load_manifest(home / "projects" / "toy.toml")
    assert manifest.hooks
    with Engine(home, Fakes()).trial("toy") as trial:
        plans = {name: trial.plan("full", variant) for name, variant in ({"baseline": Variant()} | variants).items()}
    planned = plan_run(home, manifest, manifest.hooks.read_bytes(), "full", plans, questions, runs, before)
    return open_run(home, "toy", planned, before, fresh, judged)


def result(rank: int | None = 1) -> Result:
    return Result({"retrieve": rank}, 2, 30, {"overlap": 0.5}, 0.25)


def line(row: str, key: str, number: int = 1, **more: Any) -> Line:
    told: dict[str, Any] = {"result": result(), "answer": f"{row} says {key}", "inputs": f"hash of {row} {key}"}
    return Line(row=row, question=key, number=number, **told | more)


def failed(row: str, key: str, number: int = 1) -> Line:
    return Line(row=row, question=key, number=number, error="call: RuntimeError: out of memory")


def fill(run: Run, *rows: str, but: tuple[str, ...] = ()) -> None:
    for row in rows or ("baseline", "strict"):
        for key, number in run.to_ask(row):
            if key not in but:
                run.write(line(row, key, number), [CAT, CHEESE])


def test_what_is_written_can_be_read_again(home: Path) -> None:
    run, notes = opened(home)
    assert notes == [] and not run.complete
    assert run.to_ask("baseline") == run.to_ask("strict") == [(key, 1) for key in KEYS]
    first = line("baseline", KEYS[0], warnings=["`k` is odd: 日本語"], reused=True)
    run.write(first, [CAT, CHEESE])
    run.write(line("baseline", KEYS[1]), [CHEESE])
    run.write(line("baseline", KEYS[2]), None)  # nobody says what the model was given
    run.write(line("strict", KEYS[0]), [])  # it was given nothing

    again = read_run(home, "toy", run.id)
    assert again.about == run.about and again.lines == run.lines
    kept = again.lines["baseline", KEYS[0], 1]
    assert (kept.answer, kept.result, kept.warnings, kept.reused) == (first.answer, result(), first.warnings, True)
    texts = [again.given(one) for one in again.lines.values()]
    assert texts == [[CAT, CHEESE], [CHEESE], None, []]
    # Each text is there once, however many answers were given it.
    assert (run.folder / "given.jsonl").read_bytes().count("Käse.pdf".encode()) == 1
    assert again.about.questions[1].query == "Wie heißt das?" and again.about.questions[0].expect == QUESTIONS[0].expect
    assert again.questions == QUESTIONS
    assert [(row.name, row.steps, row.args["rerank"]) for row in again.about.rows] == [
        ("baseline", ["retrieve", "rerank", "generate", "evaluate"], {}),
        ("strict", ["retrieve", "rerank", "generate", "evaluate"], {"top_k": 1}),
    ]


def test_a_run_goes_on_where_it_stopped(home: Path) -> None:
    run, _ = opened(home, runs=2)
    fill(run, "baseline")
    run.write(line("strict", KEYS[0]), [CAT])
    run.write(failed("strict", KEYS[1]), None)
    again, notes = opened(home, runs=2)
    assert again.id == run.id and not again.complete
    assert again.to_ask("baseline") == []
    assert again.to_ask("strict") == [(KEYS[0], 2), (KEYS[1], 1), (KEYS[1], 2), (KEYS[2], 1), (KEYS[2], 2)]
    (note,) = notes
    assert note.startswith("went on with the run of ") and note.endswith(": 7 of 12 answers were there")
    fill(again)
    assert again.complete and read_run(home, "toy", run.id).complete
    assert [one.error for one in again.lines.values()] == [None] * 12


def test_answers_for_the_model_are_known_after_a_stop(home: Path) -> None:
    """Also where only a step after the answer failed. The second answer of a question is never taken for its first."""
    run, _ = opened(home, runs=2)
    run.write(line("baseline", KEYS[0], inputs="a"), [CAT])
    run.write(line("baseline", KEYS[0], 2, inputs="a", answer="another"), [CAT])
    run.write(line("baseline", KEYS[1], result=None, error="evaluate failed", inputs="b"), None)
    run.write(failed("baseline", KEYS[2]), None)
    for again in (run, opened(home, runs=2)[0]):
        first, second = again.answered(1), again.answered(2)
        assert {key: output.answer for key, output in first.items()} == {
            "a": f"baseline says {KEYS[0]}",
            "b": f"baseline says {KEYS[1]}",
        }
        assert first["a"].given == [CAT] and first["b"].given is None
        assert {key: output.answer for key, output in second.items()} == {"a": "another"}


# --- when a run is the same, and when it isn't ------------------------------------------------------------------


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, Path]:
    """A home whose toy has an evaluator behind an address, and the toy's own folder, a repo with one commit."""
    root = shutil.copytree(TOY_ROOT, tmp_path / "rag", ignore=shutil.ignore_patterns("__pycache__"))
    (root / ".gitignore").write_text("ignored/\n", encoding="utf-8")
    git(root, "init", "-q")
    git(root, "add", ".")
    commit(root)
    home = make_home(tmp_path, root)
    called = 'call = "toy.answer:evaluate"'
    edit(home / "projects" / "toy.toml", called, 'url = "http://127.0.0.1:1/judge"\nheaders = { X-Team = "one" }')
    return home, root


def commit(root: Path) -> None:
    who = ("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false")
    git(root, *who, "commit", "-qam", "x", "--allow-empty")


def change(old: str, new: str) -> Callable[[Path, Path], Any]:
    return lambda home, root: edit(home / "projects" / "toy.toml", old, new)


def write(name: str, text: str) -> Callable[[Path, Path], Any]:
    def change(home: Path, root: Path) -> None:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")

    return change


def other_python(home: Path, root: Path) -> None:
    python = home / "python.exe"
    python.touch()
    file = home / "projects" / "toy.toml"
    lines = file.read_text(encoding="utf-8").splitlines()
    lines = [f"python = '{python.as_posix()}'" if line.startswith("python = ") else line for line in lines]
    file.write_text("\n".join(lines), encoding="utf-8")


def nothing(home: Path, root: Path) -> None:
    pass


@pytest.mark.parametrize(
    ("changed", "asks", "named"),
    [
        (change("k = 3", "k = 4"), {}, "`retrieve.args`"),
        (nothing, {"variants": {"strict": Variant(args={"rerank": {"top_k": 2}})}}, "`rerank.args` of `strict`"),
        (nothing, {"variants": {"loose": STRICT["strict"]}}, "the variant `loose`, the variant `strict`"),
        (change("env = {", 'env = { MODE = "s3cret",'), {}, "the environment"),
        (change('"one"', '"two"'), {}, "`evaluate.headers`"),
        (change("/judge", "/judge2"), {}, "`evaluate.url`"),
        (change('kind = "generate"', 'kind = "generate"\noutput = { given = "x" }'), {}, "`generate.output`"),
        (other_python, {}, "`python`"),
        (lambda home, root: edit(home / "projects" / "toy_hooks.py", "import", "import "), {}, "the hooks file"),
        (lambda home, root: commit(root), {}, "the target's commit"),
        (write("toy/search.py", "x = 1"), {}, "what isn't committed in toy/search.py"),
        (lambda home, root: (root / "toy" / "search.py").unlink(), {}, "what isn't committed in toy/search.py"),
        (write("toy/new Käse.py", "x = 1"), {}, "what isn't committed in toy/new Käse.py"),
        (nothing, {"questions": QUESTIONS[:2]}, "the questions"),
        (nothing, {"runs": 2}, "how often each question is asked"),
    ],
)
def test_a_change_starts_a_new_run_and_is_named(
    repo: tuple[Path, Path], changed: Callable[[Path, Path], Any], asks: dict[str, Any], named: str
) -> None:
    home, root = repo
    run, _ = opened(home)
    run.write(line("baseline", KEYS[0]), [CAT])
    changed(home, root)
    other, notes = opened(home, **asks)
    assert other.id != run.id and other.lines == {}
    (note,) = notes
    assert note.endswith(f"wasn't complete, and this is a new one, since this has changed: {named}")
    assert "s3cret" not in note


def many(home: Path, root: Path) -> None:
    write("ignored/data.py", "x")(home, root)
    write("big.csv", "x" * 1_000_000)(home, root)
    write("toy/__pycache__/x.pyc", "x")(home, root)


@pytest.mark.parametrize(
    "changed",
    [
        many,
        change("args = { k = 3 }", '# a comment\nargs = { "k" = 3 } '),
        change(
            'input = { query = "query", documents = "search_results" }',
            'input = { documents = "search_results", query = "query" }',
        ),
        change('schema = 1\nname = "toy"', 'name = "toy"\nschema = 1'),
        change('kind = "retrieve"', 'timeout_s = 5\nkind = "retrieve"'),
        lambda home, root: os.utime(root / "toy" / "search.py"),
    ],
    ids=["files that don't count", "a comment", "another order", "order on top", "a time limit", "touched"],
)
def test_what_an_answer_doesnt_depend_on_starts_no_new_run(
    repo: tuple[Path, Path], changed: Callable[[Path, Path], Any]
) -> None:
    home, root = repo
    wide = {"a": Variant(args={"retrieve": {"k": 5}, "rerank": {"top_k": 9}}), **STRICT}
    run, _ = opened(home, wide)
    changed(home, root)
    turned = {"strict": wide["strict"], "a": Variant(args={"rerank": {"top_k": 9}, "retrieve": {"k": 5}})}
    assert opened(home, turned)[0].id == run.id


def test_changes_in_a_repo_inside_the_repo_count_and_a_home_in_it_doesnt(tmp_path: Path) -> None:
    root = shutil.copytree(TOY_ROOT, tmp_path / "rag", ignore=shutil.ignore_patterns("__pycache__"))
    home = make_home(root, root)
    inner = root / "vendored"
    for folder in (root, inner):
        folder.mkdir(exist_ok=True)
        (folder / "a.py").write_text("x = 1", encoding="utf-8")
        git(folder, "init", "-q")
        git(folder, "add", "a.py")
        commit(folder)
    (root / "a.py").unlink()  # where git had a file is a folder now, which is a part of the same repo
    (root / "a.py").mkdir()
    (root / "a.py" / "b.py").write_text("x = 1", encoding="utf-8")
    run, _ = opened(home)
    run.write(line("baseline", KEYS[0]), [CAT])  # into the home, which is untracked
    assert opened(home)[0].id == run.id
    (inner / "a.py").write_text("x = 2", encoding="utf-8")
    other, (note,) = opened(home)
    assert other.id != run.id and note.endswith("what isn't committed in vendored")
    (root / "a.py" / "b.py").write_text("x = 2", encoding="utf-8")
    assert opened(home)[0].id != other.id


def test_without_git_lyra_says_what_it_cant_see(home: Path, tmp_path: Path) -> None:
    root = shutil.copytree(TOY_ROOT, tmp_path / "rag", ignore=shutil.ignore_patterns("__pycache__"))
    home = make_home(tmp_path / "other", root)
    run, notes = opened(home)
    assert notes == []
    run.write(line("baseline", KEYS[0]), [CAT])
    again, (note,) = opened(home)
    assert again.id == run.id and note.startswith("careful: went on with the run of ") and "for lack of git" in note
    fill(again)
    again, (note,) = opened(home)
    assert again.id == run.id and note.startswith("careful: nothing was asked: this is the run of ")
    assert note.endswith("for lack of git. --fresh starts anew")


# --- which run is taken -----------------------------------------------------------------------------------------


def test_a_run_that_is_complete_is_shown_again(home: Path) -> None:
    run, _ = opened(home)
    fill(run)
    again, (note,) = opened(home)
    assert again.id == run.id and again.complete and again.lines == run.lines
    assert note == f"nothing was asked: this is the run of {run.about.at.astimezone():%H:%M}. --fresh starts anew"
    new, notes = opened(home, fresh=True)
    assert new.id != run.id and new.lines == {} and notes == []
    # From now on the new one is meant, although it is empty.
    assert opened(home)[0].id == new.id


def test_an_older_run_with_the_same_settings_is_taken(home: Path) -> None:
    """A, then half of B, then A again."""
    first, _ = opened(home)
    fill(first)
    second, notes = opened(home, {})
    assert notes == [] and second.id != first.id  # nothing was left to do in the first
    second.write(line("baseline", KEYS[0]), [CAT])
    again, (note,) = opened(home)
    assert again.id == first.id and note.startswith("nothing was asked")
    assert opened(home, {})[0].id == second.id


def test_only_what_failed_is_asked_again(home: Path) -> None:
    run, _ = opened(home)
    fill(run, but=(KEYS[1],))
    for attempt in range(2):
        run.write(failed("baseline", KEYS[1]), None)
        assert run.complete is bool(attempt)  # at first, the other row hasn't been asked yet
        run.write(failed("strict", KEYS[1]), None)
        assert run.complete
        run, notes = opened(home)
        assert run.to_ask("baseline") == run.to_ask("strict") == [(KEYS[1], 1)]
        assert notes[0].endswith("4 of 6 answers were there")
        run.write(line("strict", KEYS[1]), None)
        assert run.complete and run.to_ask("strict") == []
        run.write(failed("strict", KEYS[1]), None)
    fill(run)
    assert [one.error for one in read_run(home, "toy", run.id).lines.values()] == [None] * 6


def test_a_row_whose_first_question_fails_is_at_its_end(home: Path) -> None:
    run, _ = opened(home, runs=2)
    fill(run, "baseline")
    assert not run.complete
    run.write(failed("strict", KEYS[0]), None)
    assert run.complete
    again, _ = opened(home, runs=2)
    assert len(again.to_ask("strict")) == 6
    again.write(line("strict", KEYS[0]), None)
    assert not again.complete  # it works now, so the others will be asked


# --- a saved result behind it -----------------------------------------------------------------------------------


def saved(home: Path, name: str, run: Run | None, row: str = "baseline") -> Saved:
    """A saved result in the form in which `results.save` writes it."""
    about = {"at": "2026-12-31T12:00:00+00:00", "lyra": "0.4.0", "commit": None, "pipeline": "full"}
    about |= {"steps": ["retrieve"], "args": {"retrieve": {"k": 3}}, "env": []}
    answers = {"run": run.id, "row": row, "runs": run.about.runs} if run else None
    data = {"schema": 1, **about, "results": {key: asdict(result()) for key in KEYS}, "answers": answers}
    path = home / "results" / "toy" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return load(home, "toy", name)


def test_the_answers_of_a_saved_result_come_along(home: Path) -> None:
    old, _ = opened(home, runs=2)
    fill(old)
    before = saved(home, "old", old, "strict")
    run, notes = opened(home, {}, QUESTIONS[1:], before=before)
    assert notes == [] and [(row.name, row.copied) for row in run.about.rows] == [("before", True), ("baseline", False)]
    assert [key for key in run.lines] == [("before", key, number) for key in KEYS[1:] for number in (1, 2)]
    copy = run.lines["before", KEYS[1], 2]
    assert copy.answer == f"strict says {KEYS[1]}" and run.given(copy) == [CAT, CHEESE]
    assert not run.complete and run.about.against == "old"
    assert copy.inputs and run.answered(1) == run.answered(2) == {}  # they are of older code, so none is taken over

    # A stop in the middle of the copying, or before it.
    (run.folder / "results.jsonl").unlink()
    again, _ = opened(home, {}, QUESTIONS[1:], before=before)
    assert again.id == run.id and again.lines == run.lines
    fill(again, "baseline")
    assert again.complete

    # Saved again under the same name, it is another result.
    other, _ = opened(home, {}, QUESTIONS[1:], before=saved(home, "old", old, "baseline"))
    assert other.id != run.id and other.lines["before", KEYS[1], 1].answer == f"baseline says {KEYS[1]}"


def test_a_saved_result_whose_answers_are_gone_still_works(home: Path) -> None:
    old, _ = opened(home)
    fill(old)
    before = saved(home, "old", old)
    shutil.rmtree(old.folder)
    run, (note,) = opened(home, {}, before=before)
    assert run.lines == {} and note == (
        f"the answers behind `old` can't be used, only the numbers it holds itself: the run {old.id} is gone"
    )
    fill(run, "baseline")
    assert run.complete  # nothing could be asked for the row `before`


def test_the_run_that_began_last_is_the_newest(home: Path) -> None:
    """Also of several in one second, and after the clock was set back."""
    ids = [opened(home, fresh=True)[0].id for _ in range(5)]
    assert kept_runs(home, "toy") == ids[::-1] == sorted(ids, reverse=True)
    late = home / "answers" / "toy" / "29991231-235959-zzzz"
    (home / "answers" / "toy" / ids[0]).rename(late)
    after = opened(home, fresh=True)[0].id
    assert after.startswith("30000101-000000-") and kept_runs(home, "toy")[:2] == [after, late.name]


# --- clearing up ------------------------------------------------------------------------------------------------


def three(home: Path) -> list[Run]:
    """Three runs of different settings, the first two complete, and the first one saved."""
    runs = [opened(home, variants)[0] for variants in (STRICT, {}, {"wide": Variant(args={"retrieve": {"k": 9}})})]
    fill(runs[0])
    fill(runs[1], "baseline")
    saved(home, "main", runs[0])
    return runs


def test_only_the_new_run_and_those_behind_a_saved_result_are_kept(home: Path) -> None:
    runs = three(home)
    folder = runs[0].folder.parent
    (folder / "20261231-120000-abcd").mkdir()  # a stop before anything was written into it
    (folder / "notes").mkdir()
    assert clear_up(home, "toy", runs[2]) == []
    names = {path.name for path in folder.iterdir()}
    assert names == {runs[0].id, runs[2].id, "notes", "last"} and kept_runs(home, "toy") == sorted(
        names - {"notes", "last"}, reverse=True
    )


def test_nothing_is_deleted_while_a_saved_result_cant_be_read(home: Path) -> None:
    runs = three(home)
    (home / "results" / "toy" / "torn.json").write_text("{", encoding="utf-8")
    (note,) = clear_up(home, "toy", runs[2])
    assert note.startswith("no older answers were deleted") and "'torn'" in note
    assert len(kept_runs(home, "toy")) == 3


def test_a_run_that_cant_be_deleted_is_left_for_the_next_time(home: Path) -> None:
    runs = three(home)
    with (runs[1].folder / "results.jsonl").open("rb"):  # Windows deletes no open file
        assert clear_up(home, "toy", runs[2]) == []
    assert runs[1].id not in kept_runs(home, "toy")
    assert clear_up(home, "toy", runs[2]) == [] and not runs[1].folder.exists()


def label_all(judging: Judging, does: str, by_user: bool = False, only: str = "") -> Judging:
    """Label the items whose answer has these words, by default all that wait."""
    ids = [
        one.id
        for number in judging.left
        for shown in judging.show(number)
        for one in shown.answers
        if only in one.answer
    ]
    return judging.add([Label(id=id, does=does, words="says") for id in ids], by_user)[0]


def says(judging: Judging, row: str) -> list[tuple[str, str] | None]:
    """By question, whose label the row's answer has, and what it says."""
    found = [judging.label(judging.run.lines[row, key, 1]) for key in KEYS]
    return [one and (one.by, one.label.does) for one in found]


def test_only_the_users_labels_go_over_to_a_new_run(home: Path) -> None:
    """From a run that is deleted and from one that stays, the newest first, and only for the same texts."""
    runs = [opened(home, fresh=True)[0] for _ in range(4)]
    for run in runs:
        fill(run)
    runs[3].write(line("strict", KEYS[2]), [CAT])  # the same answer, but given something else
    first, second, third, last = runs
    saved(home, "main", first)
    label_all(label_all(open_judging(first), "right", by_user=True, only=KEYS[0]), "wrong")
    label_all(open_judging(second), "wrong", by_user=True, only=f"strict says {KEYS[0]}")
    label_all(open_judging(second), "not_there", by_user=True, only=KEYS[2])
    label_all(open_judging(third), "wrong")

    judging, notes = close_run(home, "toy", last)
    assert notes == [] and set(kept_runs(home, "toy")) == {first.id, last.id}
    for now in (judging, open_judging(last)):
        assert says(now, "baseline") == [("user", "right"), None, ("user", "not_there")]
        assert says(now, "strict") == [("user", "wrong"), None, None]  # the newer label
        assert (now.users, now.done, now.asked) == (3, 3, 6)
    # The user has thought about it again. Closing it once more, as after a stop, changes nothing.
    id = next(one.id for one in [judging.label(last.lines["baseline", KEYS[0], 1])] if one)
    judging = judging.add([Label(id=id, does="wrong")], by_user=True)[0]
    written = (last.folder / "labels.jsonl").read_bytes()
    assert says(close_run(home, "toy", last)[0], "baseline")[0] == ("user", "wrong")
    assert (last.folder / "labels.jsonl").read_bytes() == written


def test_the_answers_of_a_saved_result_are_judged_again(home: Path) -> None:
    """The judge of today may be stricter than the one of then, which would look like a change."""
    old, _ = opened(home)
    fill(old)
    label_all(label_all(open_judging(old), "wrong", by_user=True, only=f"strict says {KEYS[1]}"), "right")
    run, _ = opened(home, {}, before=saved(home, "old", old, "strict"))
    fill(run, "baseline")
    judging, _ = close_run(home, "toy", run)
    assert says(judging, "before") == [None, ("user", "wrong"), None]
    assert judging.asked == 6 and judging.done == 1


@pytest.mark.parametrize("file", ["labels.jsonl", "batches.json", "results.jsonl"])
def test_a_run_with_labels_of_the_user_that_cant_be_read_stays(home: Path, file: str) -> None:
    broken, judges, last = [opened(home, fresh=True)[0] for _ in range(3)]
    for run in (broken, judges, last):
        fill(run)
    label_all(open_judging(broken), "wrong", by_user=True)
    label_all(open_judging(judges), "wrong")
    for run in (broken, judges):
        path = run.folder / file
        path.write_bytes(b"{garbage\n" + path.read_bytes())
    judging, notes = close_run(home, "toy", last)
    assert judging.done == 0 and broken.id in kept_runs(home, "toy")
    # Whose labels they are can't be seen either, if it is their file.
    left = [judges, broken] if file == "labels.jsonl" else [broken]
    assert len(notes) == len(left) and len(kept_runs(home, "toy")) == 1 + len(left)
    for run, note in zip(left, notes, strict=True):
        assert note.startswith(f"{run.folder} wasn't deleted, since it has labels") and file in note


def test_a_run_that_wasnt_judged_to_its_end_is_named(home: Path) -> None:
    run, _ = opened(home)
    fill(run)

    def judged(run: Run) -> bool:
        return open_judging(run).all_judged

    assert opened(home, judged=judged)[0].id == run.id
    (note,) = opened(home, {"strict": Variant(args={"rerank": {"top_k": 2}})}, judged=judged)[1]
    assert note.startswith("the run of ") and note.endswith(
        " wasn't judged to its end, and this is a new one, since this has changed: `rerank.args` of `strict`"
    )
    label_all(open_judging(opened(home)[0]), "right")
    shutil.rmtree(home / "answers" / "toy" / kept_runs(home, "toy")[0])
    assert opened(home, {}, judged=judged)[1] == []


def test_answers_are_judged_whose_questions_ended_well(home: Path) -> None:
    """The others aren't compared. Asked again, they may get another answer, which comes in a further batch."""
    run, _ = opened(home)
    fill(run, but=(KEYS[1],))
    for row in ("baseline", "strict"):
        run.write(line(row, KEYS[1], result=None, error="evaluate failed"), [CAT])
    assert open_judging(run).asked == 4
    run.write(line("strict", KEYS[1], answer="another one says"), [CAT])
    judging = open_judging(run)
    assert judging.asked == 5 and judging.left == [1, 2, 3]
    assert [one.answer for shown in judging.show(3) for one in shown.answers] == ["another one says"]


def test_the_newest_complete_run_and_a_later_one_that_isnt(home: Path) -> None:
    assert newest_complete(home, "toy") == (None, None)
    runs = three(home)
    order = kept_runs(home, "toy")
    complete, later = newest_complete(home, "toy")
    expected = next(one for one in order if one != runs[2].id)
    assert complete and complete.id == expected
    assert (later and later.id) == (runs[2].id if order[0] == runs[2].id else None)


def test_the_run_that_was_opened_last_is_the_one_to_judge(home: Path) -> None:
    """Also if another one, which is kept for a saved result, began after it."""
    first, _ = opened(home)
    fill(first)
    second, _ = opened(home, {})
    fill(second, "baseline")

    def found() -> tuple[str | None, str | None]:
        complete, unfinished = newest_complete(home, "toy")
        return complete and complete.id, unfinished and unfinished.id

    assert found() == (second.id, None)
    assert opened(home)[0].id == first.id and found() == (first.id, None)
    third, _ = opened(home, questions=QUESTIONS[:1])
    assert found() == (second.id, third.id)
    opened(home)
    assert found() == (first.id, third.id)  # that something was begun later and not ended is still told
    (home / "answers" / "toy" / "last").write_bytes(b"\xff../../x")  # nothing is lost with this file
    assert found() == (second.id, third.id)


# --- files that make no sense -----------------------------------------------------------------------------------


def test_a_torn_line_is_dropped_and_its_question_is_asked_again(home: Path) -> None:
    run, _ = opened(home)
    fill(run)
    whole = {name: (run.folder / name).read_bytes() for name in ("results.jsonl", "given.jsonl")}
    for cut in (1, 2, 40):
        (run.folder / "results.jsonl").write_bytes(whole["results.jsonl"][:-cut])
        seen = read_run(home, "toy", run.id)
        assert seen.to_ask("strict") == [(KEYS[2], 1)]
        assert (run.folder / "results.jsonl").stat().st_size == len(
            whole["results.jsonl"]
        ) - cut  # looking repairs nothing
        fill(opened(home)[0])
        assert {name: (run.folder / name).read_bytes() for name in whole} == whole


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        ("results.jsonl", b"{garbage\n", "results.jsonl, line 1, can't be read"),
        ("results.jsonl", b"[1]\n", "results.jsonl, line 1, can't be read: it is no table"),
        ("results.jsonl", b'{"row": 3}\n', "results.jsonl, line 1, can't be read: row"),
        ("results.jsonl", b"\xff\n", "results.jsonl, line 1, can't be read"),
        ("given.jsonl", b'{"id": 1}\n', "given.jsonl, line 1, can't be read"),
        ("given.jsonl", None, "results.jsonl, line 1, can't be read: `given.jsonl` lacks"),
        ("run.json", b"{", "run.json can't be read"),
        ("run.json", b"[]", "run.json can't be read"),
        ("run.json", b'{"schema": 1}', "run.json can't be read: id"),
    ],
)
def test_a_file_that_makes_no_sense_is_named_and_not_repaired(
    home: Path, name: str, text: bytes | None, expected: str
) -> None:
    run, _ = opened(home)
    fill(run)
    file = run.folder / name
    file.unlink() if text is None else file.write_bytes(text)
    with pytest.raises(InputError) as caught:
        read_run(home, "toy", run.id)
    assert expected in str(caught.value) and str(caught.value).endswith("--fresh starts anew")
    assert (file.read_bytes() if file.exists() else None) == text
    fresh, _ = opened(home, fresh=True)
    assert fresh.id != run.id


def test_an_empty_file_of_results_is_a_run_that_has_just_begun(home: Path) -> None:
    run, _ = opened(home)
    fill(run)
    (run.folder / "results.jsonl").write_bytes(b"")
    again, _ = opened(home)
    assert again.id == run.id and len(again.to_ask("baseline")) == 3


def test_a_run_of_a_newer_lyra_is_refused(home: Path) -> None:
    run, _ = opened(home)
    file = run.folder / "run.json"
    file.write_text(json.dumps(json.loads(file.read_text("utf-8")) | {"schema": 2, "lyra": "0.9.0"}), encoding="utf-8")
    with pytest.raises(InputError, match=r"was written by a newer version of Lyra, 0\.9\.0"):
        read_run(home, "toy", run.id)
    assert opened(home)[0].id != run.id


@pytest.mark.parametrize("id", ["../x", "..", "", "20261231-120000-abcd/..", "20261231-120000-abcd\n", "C:\\x"])
def test_only_an_id_becomes_a_path(home: Path, id: str) -> None:
    opened(home)
    with pytest.raises(InputError, match="is no run"):
        read_run(home, "toy", id)


def test_no_value_of_a_variable_or_a_header_is_in_any_file(home: Path) -> None:
    file = home / "projects" / "toy.toml"
    edit(file, "env = {", 'env = { TOKEN = "s3cret-one",')
    edit(file, 'call = "toy.answer:evaluate"', 'url = "http://127.0.0.1:1/x"\nheaders = { Key = "s3cret-two" }')
    run, _ = opened(home, {"strict": Variant(env={"OTHER": "s3cret-three"})})
    fill(run)
    data = b"".join(path.read_bytes() for path in (home / "answers").rglob("*") if path.is_file())
    assert b"s3cret" not in data and b"TOKEN" in data and b"OTHER" in data


@pytest.mark.skipif(os.name == "nt", reason="Windows gives the user's folder its own rights")
def test_only_the_user_can_open_the_folder(home: Path) -> None:
    run, _ = opened(home)
    folders = [run.folder, run.folder.parent, home / "answers"]
    assert [folder.stat().st_mode & 0o777 for folder in folders] == [0o700] * 3
