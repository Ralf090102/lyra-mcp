"""What `measure` says of answers, through the real engine and real files, with made-up answers and a made-up judge.

An answer here says itself how it is to be labelled, so the numbers can be worked out by hand: `yes` is right, `none`
says that it isn't there, anything else is wrong; `big` is a serious addition and `little` a small one. That the same
holds over real processes that are killed is in `tests/integration/test_measure_toy.py`.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from lyra.answers import kept_runs, read_run
from lyra.engine import Engine
from lyra.errors import InputError, StageFailed
from lyra.judging import Addition, Judging, Label, open_judging
from lyra.manifest import Variant, load_manifest
from lyra.measure import WORTH, Case, Comparison, Difference, Mean, Row, Share, measure, show
from lyra.questions import Question
from lyra.results import load, save
from lyra.stats import interval
from tests.toy import make_home
from tests.unit.test_answers import commit
from tests.unit.test_engine import Fakes, check
from tests.unit.test_scan import git

MORE = """
[pipelines.ask]
steps = ["retrieve", "generate"]

[pipelines.scored]
steps = ["retrieve", "generate", "evaluate"]

[pipelines.find]
steps = ["retrieve"]

[pipelines.alone]
steps = ["generate"]

[stages.own]
kind = "generate"
call = "hooks:own"
input = { query = "query" }

[pipelines.own]
steps = ["retrieve", "own"]
"""
Table = dict[str, str | list[str]]  # by question the answer, or several in their order


@pytest.fixture
def home(tmp_path: Path) -> Path:
    return with_pipelines(make_home(tmp_path))


def with_pipelines(home: Path) -> Path:
    manifest = home / "projects" / "toy.toml"
    text = manifest.read_text(encoding="utf-8").replace('reference = "reference", ', "")
    manifest.write_text(text + MORE, encoding="utf-8")
    return home


def ask(answerable: int, without: int, **facts: str) -> list[Question]:
    """a1, a2, … which the documents answer, and n1, n2, … which they don't."""
    names = [f"a{n}" for n in range(1, answerable + 1)] + [f"n{n}" for n in range(1, without + 1)]
    return [Question(name, (f"text on {name}",) if name[0] == "a" else (), None, fact(facts, name)) for name in names]


def fact(facts: dict[str, str], name: str) -> tuple[str, ...]:
    return (facts[name],) if name in facts else ()


def style(name: str) -> Variant:
    return Variant(args={"generate": {"style": name}})


class Target:
    """The target's functions, which answer from a table for each style, and count."""

    def __init__(self, plain: Table, **styles: Table) -> None:
        self.tables = {"plain": plain, **styles}
        self.asked: list[tuple[str, str]] = []  # style and question
        self.broken: set[tuple[str, str, int]] = set()  # and the time of asking, that fail

    def generate(self, query: str, documents: Any = None, style: str = "plain") -> str:
        self.asked.append((style, query))
        time = self.asked.count((style, query))
        if (style, query, time) in self.broken or (style, query, 0) in self.broken:
            raise StageFailed("call", "RuntimeError", "CUDA out of memory")
        answer = self.tables[style].get(query, "no")
        return f"{query}: {answer if isinstance(answer, str) else answer[(time - 1) % len(answer)]}"

    def functions(self) -> dict[str, Any]:
        def retrieve(query_text: str, k: int = 3) -> Any:
            return [{"id": "d", "content": f"text on {query_text}", "score": 1}] * (query_text[0] == "a")

        evaluate = lambda answer, contexts=None: {"length": len(answer)}  # noqa: E731
        return {"retrieve": retrieve, "generate": self.generate, "own": lambda query: "own", "evaluate": evaluate}


def compare(home: Path, target: Target, questions: list[Question], *styles: str, **more: Any) -> Comparison:
    engine = Engine(home, Fakes(**target.functions()))
    variants = more.pop("variants", {}) | {name: style(name) for name in styles}
    return measure(engine, "toy", more.pop("pipeline", "ask"), variants, questions, **more)


def by_words(id: str, answer: str) -> Label:
    words = answer.split()
    does = "right" if "yes" in words else "not_there" if "none" in words else "wrong"
    additions = [Addition(words=word, serious=word == "big") for word in ("big", "little") if word in words]
    return Label(id=id, does=does, words={"right": "yes", "not_there": "none"}.get(does, ""), additions=additions)


def newest(home: Path) -> Judging:
    return open_judging(read_run(home, "toy", kept_runs(home, "toy")[0]))


def judge(home: Path, label: Callable[[str, str], Label] = by_words, but: int = 0) -> Judging:
    """Label all that waits in the newest run, but for so many of the last ones."""
    judging = newest(home)
    waiting = [one for number in judging.left for shown in judging.show(number) for one in shown.answers]
    return judging.add([label(one.id, one.answer) for one in waiting[: len(waiting) - but]])[0]


def by_user(home: Path, answer: str, does: str, words: str = "", *additions: Addition) -> None:
    """The user's label for each item with this answer."""
    judging = newest(home)
    items = [item for batch in judging.batches for item in batch if item.again is None]
    ids = [item.id for item in items if judging.run.lines[item.row, item.question, item.number].answer == answer]
    assert ids
    judging.add([Label(id=id, does=does, words=words, additions=list(additions)) for id in ids], by_user=True)


def rows(done: Comparison) -> dict[str, Row]:
    return {row.name: row for row in done.rows}


def share(count: int, of: int) -> Share:
    return Share(count, of, *interval(count, of))


# --- by hand ----------------------------------------------------------------------------------------------------

ONE = Target(
    plain={"a1": "yes 40", "a2": "big", "a3": "little", "n1": "none big", "n2": "none little", "n3": "none"},
    loose={
        "a1": "yes 40",
        "a2": "yes big little blue",
        **{f"a{n}": "yes big" for n in range(3, 8)},
        "a8": "yes little",
        **{"n1": "big", "n2": "big", "n3": "yes big", "n4": "none big"},
    },
    short={"a1": "yes", "a2": "yes", "a3": "yes", "n1": "none big", "n2": "none", "n3": "none", "n4": "none"},
)


def test_one_answer_each_as_worked_by_hand(home: Path) -> None:
    """
             right (a1-a8)        serious (all)            small  not there  facts of a1 40, a2 blue, a8 7
    plain    a1              1    a2 n1               2    2      n1 n2 n3   a1
    loose    all             8    a2-a7 n1-n4        10    1      n4         a1 a2
    short    a1 a2 a3        3    n1                  1    0      all        -

    Right: loose wins 7 and loses none, p = 2/128, twice that for two variants. Short wins 2, p = 2/4.
    Made up: loose has 8 more, p = 2/256, twice that. Short has 1 fewer, p = 1.
    """
    questions = ask(8, 4, a1="40", a2="blue", a8="7")
    before = compare(home, ONE, questions, "loose", "short")
    calls = len(ONE.asked)
    assert calls == 36 and before.run and (before.run.asked, before.run.of) == (36, 36)
    # The plain and the short answers to n1 and n3 are the same, given the same, and so are two answers to a1, and
    # those that say no more than `no`: judged once.
    judging = judge(home)
    distinct = {(line.question, line.answer) for line in judging.run.lines.values()}
    assert judging.asked == len(distinct) + 3 == before.run.to_judge and before.run.judged == 0

    done = compare(home, ONE, questions, "loose", "short")
    assert len(ONE.asked) == calls and done.run and done.run.id == before.run.id
    assert done.run.notes[0].endswith("--fresh starts anew") and "nothing was asked" in done.run.notes[0]
    plain, loose, short = (row.answers for row in done.rows)
    assert plain and loose and short
    assert (plain.right, loose.right, short.right) == (share(1, 8), share(8, 8), share(3, 8))
    assert (plain.made_up, loose.made_up, short.made_up) == (share(2, 12), share(10, 12), share(1, 12))
    assert (plain.small, loose.small, short.small) == (2, 1, 0)
    assert (plain.not_there, loose.not_there, short.not_there) == (share(3, 4), share(1, 4), share(4, 4))
    assert (plain.facts, loose.facts, short.facts) == (share(1, 3), share(2, 3), share(0, 3))
    assert [one.count for one in (plain, loose, short)] == [12, 12, 12]

    row = rows(done)
    assert list(row["loose"].against) == ["found", "silent", "rank", "right", "made_up"]
    assert row["loose"].against["right"] == Difference(pytest.approx(7 / 8), 8, 7, 0, 2 / 64, "better")
    assert row["loose"].against["made_up"] == Difference(pytest.approx(8 / 12), 12, 0, 8, 2 / 128, "worse")
    assert row["short"].against["right"] == Difference(pytest.approx(2 / 8), 8, 2, 0, 0.5, "can't tell")
    assert row["short"].against["made_up"] == Difference(pytest.approx(-1 / 12), 12, 1, 0, 1.0, "can't tell")
    assert row["loose"].won == [Case("a2", "facts")] and row["loose"].lost == []
    assert row["short"].won == [] and row["short"].lost == [Case("a1", "facts", "the answer lacks its facts")]
    assert row["baseline"].missed == [Case(name, "facts", "the answer lacks its facts") for name in ("a2", "a8")]


def test_three_answers_each_as_worked_by_hand(home: Path) -> None:
    """In thirds, by question:

             right                     serious        not there          facts
    plain    a1 3, a2 1       = 4      a2 1, n1 3     n1 2, n2 3 = 5     a1 (two of three have it), not a2 (one has)
    loose    a1 2, a2-a8 3    = 23     a2 1, n1 1     0                  a2

    Right: the differences are -1/3, 2/3 and six times 1, together 19/3. Of the 256 ways to choose the signs, that much
    or more has only what was seen, the same with a1 turned as well, and the opposites of both: p = 4/256.
    """
    target = Target(
        plain={
            "a1": ["yes 40", "yes 40", "yes"],
            "a2": ["yes blue", "no", "no big"],
            "a3": ["little", "no", "little"],
            "n1": ["none big", "none big", "big"],
            "n2": "none",
        },
        loose={
            "a1": ["yes", "yes 40", "no"],
            "a2": ["yes blue", "yes blue", "yes big"],
            **{f"a{n}": "yes" for n in range(3, 9)},
            "n1": ["no", "no", "big"],
        },
    )
    questions = ask(8, 4, a1="40", a2="blue")
    first = compare(home, target, questions, "loose", runs=3)
    assert len(target.asked) == 72 and first.run and first.run.of == 72
    judge(home)
    plain, loose = compare(home, target, questions, "loose", runs=3).rows
    assert len(target.asked) == 72 and plain.answers and loose.answers
    one, other = plain.answers, loose.answers
    assert (one.right, other.right) == (Mean(pytest.approx(4 / 24), 8), Mean(pytest.approx(23 / 24), 8))
    assert (one.made_up, other.made_up) == (Mean(pytest.approx(4 / 36), 12), Mean(pytest.approx(2 / 36), 12))
    assert (one.not_there, other.not_there) == (Mean(pytest.approx(5 / 12), 4), Mean(0.0, 4))
    assert (one.small, other.small, one.count) == (2, 0, 36)
    assert (one.facts, other.facts) == (share(1, 2), share(1, 2))
    assert loose.against["right"] == Difference(pytest.approx(19 / 24), 8, 7, 1, 4 / 256, "better")
    assert loose.against["made_up"] == Difference(pytest.approx(-2 / 36), 12, 1, 0, 1.0, "can't tell")
    assert [(case.query, case.measure) for case in loose.won + loose.lost] == [("a2", "facts"), ("a1", "facts")]
    # What v3 measures comes from the first answer, and is the same in both.
    assert plain.found == loose.found == share(8, 8) and plain.documents == pytest.approx(8 / 12)


@pytest.mark.parametrize(
    ("variants", "p", "verdicts"), [(1, 22 / 1024, ("better", "worse")), (3, 66 / 1024, ("can't tell",) * 2)]
)
def test_nine_to_one_is_a_verdict_for_one_variant_and_none_for_three(
    home: Path, variants: int, p: float, verdicts: tuple[str, str]
) -> None:
    plain: Table = {f"a{n}": "no" for n in range(1, 10)} | {"a10": "yes big"}
    other: Table = {f"a{n}": "yes big" for n in range(1, 10)} | {"a10": "no"}
    target = Target(plain, v1=other, v2=plain, v3=plain)
    names = [f"v{n}" for n in range(1, variants + 1)]
    compare(home, target, ask(12, 0), *names)
    judge(home)
    row = compare(home, target, ask(12, 0), *names).rows[1]
    right, made_up = row.against["right"], row.against["made_up"]
    assert (right.won, right.lost, made_up.won, made_up.lost) == (9, 1, 1, 9)
    assert right.p == made_up.p == pytest.approx(p) and (right.verdict, made_up.verdict) == verdicts


# --- what comes when ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("missing", [20, 1])
def test_until_all_are_judged_there_is_no_share_and_no_verdict(home: Path, missing: int) -> None:
    """Also if only the second look at one answer is missing. What needs no judge is there at once."""
    questions = ask(8, 4, a1="40", a2="blue", a8="7")
    compare(home, ONE, questions, "loose", "short")
    judging = judge(home, but=missing)
    done = compare(home, ONE, questions, "loose", "short")
    assert done.run and (done.run.judged, done.run.to_judge) == (judging.asked - missing, judging.asked)
    assert done.run.waiting == judging.left != []
    for row, facts in zip(done.rows, (1, 2, 0), strict=True):
        one = row.answers
        assert one and (one.right, one.made_up, one.small, one.not_there, one.facts) == (None,) * 4 + (share(facts, 3),)
        assert row.found == share(8, 8) and not {"right", "made_up"} & row.against.keys()
    assert not any("judge" in note for note in done.notes)


def test_a_question_with_an_answer_that_failed_is_left_out(home: Path) -> None:
    """With two answers each, one of them failed. Asked again, only that one is, and then the question counts."""
    target = Target({"a1": "yes", "a2": ["yes", "no"], "a3": "yes"}, other={})
    target.broken = {("plain", "a2", 2)}
    first = compare(home, target, ask(3, 0), "other", runs=2)
    row = first.rows[0]
    assert (row.failed, len(row.results)) == (
        1,
        2,
    ) and row.error == '"a2": generate: RuntimeError during call: CUDA out of memory'
    assert row.answers and row.answers.count == 4 and first.run and (first.run.asked, first.run.of) == (11, 12)
    judge(home)
    target.asked.clear()
    target.broken = set()
    again = compare(home, target, ask(3, 0), "other", runs=2)
    assert target.asked == [("plain", "a2")] and again.rows[0].failed == 0
    assert again.run and again.run.notes[0].endswith("11 of 12 answers were there")


def test_a_comparison_that_ran_out_of_time_goes_on(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each answer takes ten seconds. The first call doesn't even reach the baseline's end."""
    now = [0.0]
    monkeypatch.setattr("lyra.measure.monotonic", lambda: now[0])

    class Slow(Target):
        def generate(self, *given: Any, **more: Any) -> str:
            now[0] += 10
            return super().generate(*given, **more)

    target, questions = Slow({"a1": "yes 40"}, other={}), ask(4, 1, a1="40")
    first = compare(home, target, questions, "other", limit_s=25)
    assert first.rows == [] and first.unfinished == ["baseline", "other"] and first.never_found == []
    assert first.run and (first.run.asked, first.run.of, first.run.seconds_each) == (3, 10, 10)
    assert first.notes == [
        "25 s were over after 3 of 10 answers. They are kept, and the same comparison goes on from there"
    ]
    with pytest.raises(InputError, match="nothing was saved as 'x', since not all questions have been asked yet"):
        save(home, "toy", "x", first)
    second = compare(home, target, questions, "other", limit_s=35)
    assert [row.name for row in second.rows] == ["baseline"] and second.unfinished == ["other"]
    assert second.run and second.run.notes[0].endswith("3 of 10 answers were there") and second.run.to_judge == 0
    assert second.rows[0].answers and second.rows[0].answers.facts == share(1, 1)
    third = compare(home, target, questions, "other", limit_s=35)
    assert third.unfinished == [] and third.run and third.run.asked == 10 and third.run.to_judge > 0
    assert len(target.asked) == 10 == len(set(target.asked))


def test_a_stop_keeps_what_there_is(home: Path) -> None:
    target = Target({"a1": "yes"}, other={})
    engine = Engine(home, Fakes(**target.functions()))

    def stop(row: str, done: int, of: int) -> None:
        if done == 2:
            engine.stop("toy")

    done = measure(engine, "toy", "ask", {"other": style("other")}, ask(4, 0), progress=stop)
    assert done.rows == [] and "toy was stopped after 2 of 8 answers. They are kept" in done.notes[0]
    seen: list[tuple[str, int, int]] = []
    compare(home, target, ask(4, 0), "other", progress=lambda *told: seen.append(told))
    assert seen == [("baseline", 3, 4), ("baseline", 4, 4), *(("other", n, 4) for n in range(1, 5))]
    seen.clear()
    compare(home, target, ask(4, 0), "other", progress=lambda *told: seen.append(told))
    assert seen == [("baseline", 4, 4), ("other", 4, 4)]


def test_the_second_answer_is_taken_over_as_the_second(home: Path) -> None:
    """Also after a stop: `wide` finds the same documents, so its model would get the same as the baseline's."""
    target = Target({"a1": ["yes", "no"], "a2": ["no", "yes"]})
    engine = Engine(home, Fakes(**target.functions()))
    wide = {"wide": Variant(args={"retrieve": {"k": 9}})}

    def stop(row: str, done: int, of: int) -> None:
        if row == "wide":
            engine.stop("toy")

    measure(engine, "toy", "ask", wide, ask(2, 0), runs=2, progress=stop)
    done = compare(home, target, ask(2, 0), variants=wide, runs=2)
    assert len(target.asked) == 4 and done.run and done.run.asked == 8
    run = newest(home).run
    for question in run.questions:
        first, second = ([line.answer for line in run.answers(row, question.key)] for row in ("baseline", "wide"))
        assert first == second and len(set(first)) == 2


def test_the_first_error_ends_it_only_while_nothing_has_worked(home: Path) -> None:
    target = Target({"a1": "yes"})
    target.broken = {("plain", "a1", 1), ("plain", "a3", 1)}
    with pytest.raises(StageFailed, match="CUDA"):
        compare(home, target, ask(3, 0))
    assert compare(home, target, ask(3, 0)).rows[0].failed == 1  # a3
    target.broken = {("plain", "a3", 0)}
    done = compare(home, target, ask(3, 0))
    assert done.rows[0].failed == 1 and target.asked[-1] == ("plain", "a3")


def test_a_run_that_was_left_behind_is_named(home: Path) -> None:
    """Not one in which nothing was asked, nor one that was judged to its end."""

    def left(*styles: str) -> list[str]:
        done = compare(home, target, ask(3, 0), *styles)
        assert done.run
        return done.run.notes

    target = Target({"a1": "yes"}, one={}, two={}, three={})
    target.broken = {("plain", "a1", 1)}
    with pytest.raises(StageFailed):
        compare(home, target, ask(3, 0))
    assert left("one") == []
    (note,) = left("two")
    assert "wasn't judged to its end, and this is a new one, since this has changed: the variant `two`" in note
    judge(home)
    assert left("three") == []


def test_files_that_change_while_it_is_asked_are_named(tmp_path: Path) -> None:
    """A RAG that writes into its own repo looks like one whose code has changed, so nothing would go on."""
    root = tmp_path / "rag"
    root.mkdir()
    (root / "log.txt").write_text("", encoding="utf-8")
    git(root, "init", "-q")
    git(root, "add", ".")
    commit(root)
    home, target = with_pipelines(make_home(tmp_path, root)), Target({"a1": "yes"})
    log = [str(n) for n in range(20)]

    def ask_and_log() -> Comparison:
        functions = target.functions() | {
            "generate": lambda query, documents: (root / "log.txt").write_text(log.pop()) and query  # noqa: PLW1514
        }
        return measure(Engine(home, Fakes(**functions)), "toy", "ask", {}, ask(2, 0))

    first = ask_and_log()
    told = (
        "careful: log.txt changed in the RAG's repo while it was asked. If the RAG writes that itself, have git ignore "
        "it, or the same comparison will ask everything again"
    )
    assert first.run and first.run.notes == [told]
    second = ask_and_log()
    assert second.run and second.run.id != first.run.id
    assert "what isn't committed in log.txt" in second.run.notes[0] and second.run.notes[1:] == [told]

    git(root, "rm", "-q", "--cached", "log.txt")
    (root / ".gitignore").write_text("log.txt", encoding="utf-8")
    git(root, "add", ".")
    commit(root)
    third = ask_and_log()
    assert third.run and "careful" not in str(third.run.notes)
    again = ask_and_log()
    assert again.run and again.run.id == third.run.id and "nothing was asked" in again.run.notes[0]


def test_repeats_only_for_rows_that_all_answer(home: Path) -> None:
    target = Target({"a1": "yes"})
    for runs in (0, 11):
        with pytest.raises(InputError, match=f"`runs` is {runs}, and a question can be asked 1 to 10 times"):
            compare(home, target, ask(1, 0), runs=runs)
    plain = {"plain": Variant(pipeline="query")}
    with pytest.raises(InputError, match="these rows have no step of kind generate: plain"):
        compare(home, target, ask(1, 0), runs=2, variants=plain)
    assert target.asked == [] and not (home / "answers").exists()
    done = compare(home, target, ask(1, 0), variants=plain)
    assert done.run is None and [row.answers for row in done.rows] == [None, None]
    assert "no answers were kept, since these rows have none: plain" in done.notes
    alone = compare(home, target, ask(1, 0), pipeline="query")
    assert alone.run is None and not any("kept" in note for note in alone.notes) and not (home / "answers").exists()
    assert compare(home, target, ask(1, 0), runs=10).run


# --- notes --------------------------------------------------------------------------------------------------------


def judged(home: Path, target: Target, questions: list[Question], *styles: str, **more: Any) -> Comparison:
    compare(home, target, questions, *styles, **more)
    judge(home)
    return compare(home, target, questions, *styles, **more)


def test_what_is_said_of_the_judge(home: Path) -> None:
    """24 different answers, of which 3 are judged twice."""
    target = Target({f"a{n}": "yes" for n in range(1, 13)}, other={f"a{n}": "yes big" for n in range(1, 7)})
    questions = ask(12, 0)
    compare(home, target, questions, "other")
    twice = {item.id for batch in newest(home).batches for item in batch if item.again}
    assert len(twice) == 3
    judge(home)
    steady = compare(home, target, questions, "other")
    assert steady.notes[:2] == ["the judge gave the same label twice for 3 of 3", WORTH]

    def unsteady(id: str, answer: str) -> Label:
        turned = Label(id=id, does="wrong") if "yes" in answer else Label(id=id, does="right", words=answer)
        return turned if id == min(twice) else by_words(id, answer)

    compare(home, target, questions, "other", fresh=True)
    twice = {item.id for batch in newest(home).batches for item in batch if item.again}
    judge(home, unsteady)
    told = compare(home, target, questions, "other").notes[0]
    assert told == (
        "careful: the judge gave the same label twice for 2 of 3, so the verdicts on the answers may not hold"
    )
    compare(home, target, questions, "other", fresh=True)
    judge(home, lambda id, answer: Label(id=id, does="right", words=answer))
    notes = compare(home, target, questions, "other").notes
    assert any("not one addition in 24 answers" in note for note in notes)


def test_the_users_labels_count_and_are_told(home: Path) -> None:
    target = Target({"a1": "yes big", "a2": "yes"}, other={})
    before = judged(home, target, ask(2, 0), "other")
    assert before.rows[0].answers and before.rows[0].answers.made_up == share(1, 2)
    assert not any("the user's own" in note for note in before.notes) and before.run and before.run.users == 0
    by_user(home, "a1: yes big", "right", "yes")
    done = compare(home, target, ask(2, 0), "other")
    assert done.rows[0].answers and done.rows[0].answers.made_up == share(0, 2)
    assert done.run and done.run.users == 1
    assert "1 of the labels is the user's own, and count more than the judge's" in done.notes


def test_two_verdicts_that_point_in_different_directions(home: Path) -> None:
    questions = ask(8, 4, a1="40", a2="blue", a8="7")
    done = judged(home, ONE, questions, "loose", "short")
    told = "right is better and made up is worse: which counts more is for you to say"
    assert [told in row.notes for row in done.rows] == [False, True, False]
    assert "right: 2 questions changed, all won; it takes 7 for a verdict" in rows(done)["short"].notes
    assert "made_up: 1 question changed, and was won; it takes 7 for a verdict" in rows(done)["short"].notes
    # n3 of `loose` was answered right, although the set says that there is no answer.
    (note,) = [note for note in done.notes if "may lack a quote" in note]
    assert note.startswith("1 question without an answer") and note.endswith('"n3"')
    assert not any("may lack" in note for note in judged(home, ONE, questions, "short").notes)


def test_one_verdict_points_in_one_direction(home: Path) -> None:
    done = judged(home, Target({"a1": "yes"}, other={f"a{n}": "yes" for n in range(1, 9)}), ask(8, 0), "other")
    assert [done.rows[1].against[name].verdict for name in ("right", "made_up")] == ["better", "can't tell"]
    assert not any("counts more" in note for note in done.rows[1].notes)


def test_only_a_variant_whose_answers_are_the_same_too_changes_nothing(home: Path) -> None:
    """The documents are the same in all rows: only the prompt differs."""
    target = Target({"a1": "yes"}, same={"a1": "yes"}, other={"a1": "yes", "a5": "yes"})
    done = compare(home, target, ask(5, 1), "same", "other")
    told = [
        any("it gave the same result as baseline for all 6 questions" in note for note in row.notes)
        for row in done.rows
    ]
    assert told == [False, True, False]


def test_an_answer_that_nobody_can_judge_has_no_share(home: Path) -> None:
    """`own` doesn't say what its model was given."""
    target = Target({"a1": "yes", "a2": "big"})
    done = judged(home, target, ask(2, 1, a1="own"), variants={"own": Variant(pipeline="own")})
    plain, own = (row.answers for row in done.rows)
    assert plain and own and plain.right == share(1, 2) and (own.right, own.made_up, own.small) == (None, None, None)
    assert own.facts == share(1, 1) and not {"right", "made_up"} & done.rows[1].against.keys()
    assert any("the answers of own can't be judged" in note for note in done.notes)


def test_a_model_that_may_answer_from_what_it_knows(home: Path) -> None:
    """The same labels: what is made up where there is no answer doesn't count then."""
    target = Target({"a1": "yes big", "n1": "big", "n2": "none"}, other={"n1": "none", "n2": "yes big"})
    strict = judged(home, target, ask(2, 2), "other")
    calls = len(target.asked)
    manifest = home / "projects" / "toy.toml"
    manifest.write_text(manifest.read_text("utf-8") + '[answers]\nwithout_a_source = "own_knowledge"\n', "utf-8")
    knows = compare(home, target, ask(2, 2), "other")
    assert len(target.asked) == calls
    assert [row.answers and row.answers.made_up for row in strict.rows] == [share(2, 4), share(1, 4)]
    assert [row.answers and row.answers.made_up for row in knows.rows] == [share(1, 2), share(0, 2)]
    for one, other in zip(strict.rows, knows.rows, strict=True):
        assert one.answers and other.answers
        assert (one.answers.right, one.answers.not_there) == (other.answers.right, other.answers.not_there)
    assert [any("own_knowledge" in note for note in done.notes) for done in (strict, knows)] == [False, True]


# --- against a saved result ---------------------------------------------------------------------------------------


def test_the_answers_of_a_saved_result_are_judged_among_the_new_ones(home: Path) -> None:
    questions = ask(4, 2)
    old = Target({"a1": "yes", "a2": "yes big", "n1": "none"})
    save(home, "toy", "old", judged(home, old, questions))
    by_user(home, "a2: yes big", "right", "yes")
    asked = len(old.asked)

    new = Target({"a1": "yes", "a3": "yes", "n1": "none", "n2": "big"})
    before = load(home, "toy", "old")
    done = compare(home, new, questions, before=before)
    assert (len(old.asked), len(new.asked)) == (asked, 6) and [row.name for row in done.rows] == ["before", "now"]
    # Eight different answers: a1, a4, n1 are the same in both. Only the user's label came along.
    assert done.run and (done.run.judged, done.run.to_judge, done.run.users) == (1, 9, 1)
    judge(home)
    done = compare(home, new, questions, before=before)
    then, now = (row.answers for row in done.rows)
    assert then and now and (then.right, now.right) == (share(2, 4), share(2, 4))
    assert (then.made_up, now.made_up) == (share(0, 6), share(1, 6))
    assert (now.count, len(new.asked)) == (6, 6)
    by_user(home, "a2: yes big", "wrong", "", Addition(words="big", serious=True))
    then = compare(home, new, questions, before=before).rows[0].answers
    assert then and (then.right, then.made_up) == (share(1, 4), share(1, 6))


def test_a_saved_result_is_compared_with_as_many_answers_as_it_has(home: Path) -> None:
    """The mean of three answers lies nearer to the middle than a single one, so chance would look like a change."""
    target, questions = Target({"a1": ["no 40", "yes 40", "yes"]}), ask(2, 1, a1="40")
    save(home, "toy", "old", compare(home, target, questions, runs=3))
    before, asked = load(home, "toy", "old"), len(target.asked)
    for runs in (1, 4):
        with pytest.raises(InputError) as told:
            compare(home, target, questions, before=before, runs=runs)
        assert str(told.value) == (
            f"`old` has 3 answers to each question, and this would ask for {runs}. `runs` has to be 3 here too"
        )
    assert len(target.asked) == asked
    done = compare(home, target, questions, before=before, runs=3)
    assert [row.answers and row.answers.count for row in done.rows] == [9, 9]
    assert len(compare(home, target, questions, pipeline="find", before=before).rows) == 2  # it answers nothing


def test_warnings_of_the_saved_run_arent_repeated(home: Path) -> None:
    target = Target({"a1": "yes"})
    first = compare(home, target, ask(2, 0))
    save(home, "toy", "old", first)
    assert any("never been checked" in note for note in first.notes)
    check(home, "retrieve", "generate", **target.functions())
    done = compare(home, target, ask(2, 0), before=load(home, "toy", "old"))
    assert not any("never been checked" in note for note in done.notes)


def test_facts_can_be_compared_without_the_answers(home: Path) -> None:
    """As in CI, which has the saved file and no folder of answers. a1 had its fact and loses it; a2 never had it; the
    facts of a3 have changed since; and a4 has none any more."""
    old = Target({"a1": "yes 40", "a2": "no", "a3": "yes 7", "a4": "yes"})
    save(home, "toy", "old", compare(home, old, ask(4, 0, a1="40", a2="blue", a3="7", a4="yes")))
    before = load(home, "toy", "old")
    asked = ask(4, 0, a1="40", a2="blue", a3="8")
    new = Target({"a2": "blue", "a3": "8"})

    def facts(done: Comparison) -> tuple[Any, ...]:
        then, now = (row.answers and row.answers.facts for row in done.rows)
        return then, now, [case.query for case in done.rows[1].won], [case.query for case in done.rows[1].lost]

    # With the answers there, they are looked at again.
    assert facts(compare(home, new, asked, before=before)) == (share(1, 3), share(2, 3), ["a2", "a3"], ["a1"])
    for run in kept_runs(home, "toy"):
        for file in (home / "answers" / "toy" / run).iterdir():
            file.unlink()
        (home / "answers" / "toy" / run).rmdir()
    done = compare(home, new, asked, before=before)
    assert facts(done) == (share(1, 2), share(2, 3), ["a2"], ["a1"])
    assert "`old` has no answers here, so right and made up have no verdict" in done.notes
    assert done.run and "the answers behind `old` can't be used" in done.run.notes[0]
    judge(home)
    done = compare(home, new, asked, before=before)
    then, now = (row.answers for row in done.rows)
    assert then and now and then.right is None and now.right == share(0, 4)
    assert not {"right", "made_up"} & done.rows[1].against.keys()
    text = (home / "results" / "toy" / "old.json").read_text("utf-8")
    assert "blue" not in text and '"had": true' in text


# --- the edges ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answerable", "without", "right", "not_there"),
    [(0, 3, None, share(1, 3)), (3, 0, share(1, 3), None), (1, 0, share(1, 1), None), (0, 1, None, share(1, 1))],
)
def test_sets_of_one_kind_or_one_question(
    home: Path, answerable: int, without: int, right: Any, not_there: Any
) -> None:
    target = Target({"a1": "yes", "n1": "none"}, other={})
    done = judged(home, target, ask(answerable, without), "other")
    one, other = (row.answers for row in done.rows)
    assert (
        one and other and (one.right, one.not_there, one.made_up) == (right, not_there, share(0, answerable + without))
    )
    assert [name for name in done.rows[1].against if name in ("right", "made_up")] == ["right"] * (
        right is not None
    ) + ["made_up"]


def test_a_row_whose_every_answer_failed(home: Path) -> None:
    target = Target({"a1": "yes"}, other={})
    target.broken = {("other", "a1", 0)}
    done = judged(home, target, ask(3, 0), "other")
    first, other = done.rows
    assert first.answers and first.answers.right == share(1, 3)
    assert (other.answers, other.results, other.failed) == (None, {}, 1) and other.against == {}


def test_answers_that_are_all_empty_are_wrong_without_a_judge(home: Path) -> None:
    class Silent(Target):
        def generate(self, *given: Any, **more: Any) -> str:
            super().generate(*given, **more)
            return "  \n"

    done = compare(home, Silent({}), ask(2, 1, a1="40"))
    one = done.rows[0].answers
    assert one and (one.right, one.made_up, one.not_there, one.facts) == (
        share(0, 2),
        share(0, 3),
        share(0, 1),
        share(0, 1),
    )
    assert done.run and (done.run.to_judge, done.run.waiting) == (0, []) and WORTH not in done.notes


def test_scores_are_the_means_over_a_questions_answers(home: Path) -> None:
    target = Target({"a1": ["yes", "no", "no big"]})  # with "a1: " before it, 7, 6 and 10 characters
    done = compare(home, target, ask(1, 0), pipeline="scored", runs=3)
    assert done.rows[0].scores == {"length": Mean(pytest.approx(23 / 3), 1)}


def test_a_run_shows_the_same_from_the_disk_alone(home: Path) -> None:
    """As `lyra answers` will show it: from the run, the manifest and the questions."""
    questions = [*ask(8, 4, a1="40", a2="blue", a8="7"), Question("late", ("text on late",))]
    save(home, "toy", "old", judged(home, ONE, questions))
    before = load(home, "toy", "old")
    asked = [one for one in questions if one.query != "a4"]
    compare(home, ONE, asked, "loose", before=before)
    judge(home)
    done = compare(home, ONE, asked, "loose", before=before)
    run = newest(home)
    again = show(run.run, run, load_manifest(home / "projects" / "toy.toml"), asked)
    assert done.run and again.run and done.run.notes and any("isn't in the set any more" in note for note in done.notes)
    for name in Comparison.__dataclass_fields__:
        if name != "run":
            assert getattr(again, name) == getattr(done, name), name
    assert (again.run.id, again.run.judged, again.run.asked) == (done.run.id, done.run.judged, done.run.asked)


# --- chance -------------------------------------------------------------------------------------------------------


def chances(chance: random.Random, count: int) -> list[float]:
    """How often each question is answered right by a model that isn't sure of itself."""
    return [chance.betavariate(0.3, 0.7) for _ in range(count)]


def verdicts(chance: random.Random, count: int, runs: int, moved: float) -> Counter[str]:
    """Of comparisons of 108 questions under two settings of which neither is better."""
    from lyra.measure import Answers, _judged

    asked, seen = [Question(f"q{n}", ("a quote",)) for n in range(108)], Counter[str]()

    def row(name: str, chances: list[float]) -> Row:
        values = {
            q.key: sum(chance.random() < p for _ in range(runs)) / runs for q, p in zip(asked, chances, strict=True)
        }
        answers = Answers(108 * runs, values={"right": values, "made_up": dict(values)})
        return Row(name, "ask", [], {}, [], 0, None, {}, answers=answers)

    for _ in range(count):
        one = chances(chance, 108)
        other = list(one)
        for n in range(108):
            if chance.random() < moved:
                chance.choice([one, other])[n] = chance.choice([0.02, 0.98])
        (judged,) = _judged(row("baseline", one), [row("v", other)], asked, 1, [])
        assert {judged.against[name].verdict for name in ("right", "made_up")} in ({"better", "worse"}, {"can't tell"})
        seen[judged.against["right"].verdict] += 1
    return seen


@pytest.mark.parametrize(("runs", "moved", "count"), [(1, 0.0, 1000), (3, 0.0, 100), (3, 0.15, 100)])
def test_a_setting_that_changes_nothing_on_the_whole_seldom_gets_a_verdict(runs: int, moved: float, count: int) -> None:
    """The whole check, 2,000 comparisons for each of these and with three variants, is in `specs/board.md`."""
    seen = verdicts(random.Random(7), count, runs, moved)
    assert seen["better"] + seen["worse"] <= 0.05 * count + 2 * (0.05 * 0.95 * count) ** 0.5, seen
