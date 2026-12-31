"""`measure` through the real engine, with `Fake` from `test_engine.py` in place of the target's process.

What that can't prove, that a comparison over real processes gives what the target's own functions give, is in
`tests/integration/test_measure_toy.py`.
"""

from __future__ import annotations

import random
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from lyra.engine import Engine
from lyra.errors import InputError, LyraError, StageFailed, TrialStopped, WorkerError
from lyra.manifest import Manifest, Stage, Variant
from lyra.measure import Case, Comparison, Difference, Mean, Row, Share, measure
from lyra.models import StageOutput
from lyra.questions import Question
from lyra.results import load, may_save, save
from tests.toy import make_home
from tests.unit.test_engine import Fake, Fakes, check, edit

A, B, C, X, Y = "alpha 1234", "beta 2" + "." * 14, "gamma 3" + "." * 23, "none", "nothin"
# What the index holds for each question, best first.
INDEX = {
    "q1": [(A, 0.9), (X, 0.5), (Y, 0.2)],
    "q2": [(X, 0.8), (B, 0.6), (Y, 0.1)],
    "q3": [(X, 0.7), (Y, 0.6), (C, 0.3)],
    "n1": [(X, 0.4)],
    "n2": [],
}
FIVE = [
    Question("q1", ("Alpha 1",)),
    Question("q2", ("beta 2", "delta 4")),
    Question("q3", ("gamma 3",)),
    Question("n1", ()),
    Question("n2", ()),
]
SECONDS = {"q1": 60, "q2": 1, "q3": 2, "n1": 3, "n2": 10}


def retrieve(query_text: str, k: int = 2) -> Any:
    return [{"id": text, "content": text, "score": score} for text, score in INDEX.get(query_text, [])[:k]]


def rerank(query: str, search_results: list[dict[str, Any]], cut: float = 0.5) -> Any:
    return [found for found in search_results if found["score"] >= cut]


class Timed(Fake):
    """Says how long a call took as `SECONDS` has it, half for each stage, and that a stage's first call was cold."""

    def call(self, stage: Stage, input: dict[str, Any], *rest: Any) -> StageOutput:
        cold = stage.name not in [name for name, _ in self.calls]
        output = super().call(stage, input, *rest)
        return output.model_copy(update={"cold": cold, "seconds": SECONDS.get(input.get("query", ""), 1) / 2})


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = make_home(tmp_path)
    manifest = home / "projects" / "toy.toml"
    manifest.write_text(manifest.read_text(encoding="utf-8").replace("args = { k = 3 }", "args = { k = 2 }"), "utf-8")
    return home


def variant(pipeline: str | None = None, env: dict[str, str] | None = None, **args: dict[str, Any]) -> Variant:
    return Variant(pipeline=pipeline, env=env or {}, args=args)


OPEN = variant(retrieve={"k": 3}, rerank={"cut": 0})
STRICT = variant(rerank={"cut": 0.7})


def compare(home: Path, variants: dict[str, Variant], questions: list[Question] = FIVE, **more: Any) -> Comparison:
    functions = {"retrieve": retrieve, "rerank": rerank, **more.pop("functions", {})}
    engine = Engine(home, more.pop("fakes", None) or Fakes(Timed, **functions))
    return measure(engine, "toy", more.pop("pipeline", "query"), variants, questions, **more)


def rows(comparison: Comparison) -> dict[str, Row]:
    return {row.name: row for row in comparison.rows}


def test_every_field_as_worked_by_hand(home: Path) -> None:
    """
    After retrieve / after rerank, right ones in capitals:

              q1            q2            q3            n1        n2
    baseline  A x / A x     x B / x B     x y / x y     x / -     - / -
    open      A x y / A x y x B y / x B y x y C / x y C x / x     - / -
    strict    A x / A       x B / x       x y / x       x / -     - / -
    """
    done = compare(home, {"open": OPEN, "strict": STRICT})
    assert (done.project, done.pipeline, done.answerable, done.unanswerable, done.skipped) == ("toy", "query", 3, 2, 0)
    assert done.unfinished == [] and done.never_found == []
    baseline, opened, strict = done.rows
    assert [row.name for row in done.rows] == ["baseline", "open", "strict"]
    for row in done.rows:
        assert (row.pipeline, row.steps, row.failed, row.error) == ("query", ["retrieve", "rerank"], 0, None)
        assert row.scores == {}
    # The medians of 1, 2, 3 and 10, since the first question was cold, and of all five.
    assert [row.seconds for row in done.rows] == [2.5, 3, 3]

    assert (baseline.found, baseline.silent) == (approx(2, 3, 0.2077, 0.9385), approx(2, 2, 0.3424, 1))
    assert baseline.found_after == {"retrieve": 2, "rerank": 2}
    assert (baseline.rank, baseline.documents, baseline.characters) == pytest.approx((0.5, 1.2, 9.6))
    assert baseline.missed == [Case("q3", "found", "retrieve never found it")]
    assert (baseline.against, baseline.won, baseline.lost) == ({}, [], [])

    assert (opened.found, opened.silent) == (approx(3, 3, 0.4385, 1), approx(1, 2, 0.0945, 0.9055))
    assert opened.found_after == {"retrieve": 3, "rerank": 3}
    assert (opened.rank, opened.documents, opened.characters) == pytest.approx((11 / 18, 2.0, 18.8))
    assert opened.missed == [Case("n1", "silent", "not silent")]
    assert opened.won == [Case("q3", "found")] and opened.lost == [Case("n1", "silent", "no longer silent")]
    assert opened.against == {
        "found": Difference(pytest.approx(1 / 3), 3, 1, 0, 1.0, "can't tell"),
        "silent": Difference(pytest.approx(-1 / 2), 2, 0, 1, 1.0, "can't tell"),
        "rank": Difference(pytest.approx(1 / 9), 3, 1, 0, 1.0, "can't tell"),
    }

    assert (strict.found, strict.silent) == (approx(1, 3, 0.0615, 0.7923), approx(2, 2, 0.3424, 1))
    assert strict.found_after == {"retrieve": 2, "rerank": 1}
    assert (strict.rank, strict.documents, strict.characters) == pytest.approx((1 / 3, 0.6, 3.6))
    assert strict.missed == [
        Case("q2", "found", "dropped by rerank"),
        Case("q3", "found", "retrieve never found it"),
    ]
    assert strict.won == [] and strict.lost == [Case("q2", "found", "dropped by rerank")]
    assert strict.against == {
        "found": Difference(pytest.approx(-1 / 3), 3, 0, 1, 1.0, "can't tell"),
        "silent": Difference(0.0, 2, 0, 0, 1.0, "can't tell"),
        "rank": Difference(pytest.approx(-1 / 6), 3, 0, 1, 1.0, "can't tell"),
    }


def approx(count: int, of: int, low: float, high: float) -> Share:
    """The intervals are those of a table for Wilson's."""
    return Share(count, of, pytest.approx(low, abs=1e-4), pytest.approx(high, abs=1e-4))  # type: ignore[arg-type]


def test_what_was_kept_of_each_question_holds_no_text(home: Path) -> None:
    (row,) = compare(home, {}).rows
    assert list(row.results) == [question.key for question in FIVE]
    second = row.results[FIVE[1].key]
    assert (second.ranks, second.documents, second.characters) == ({"retrieve": 2, "rerank": 2}, 2, 24)
    assert (second.scores, second.seconds) == ({}, 1) and row.results[FIVE[0].key].seconds is None  # it was cold
    assert not any(text in repr(row.results) for text in (*INDEX, "none", "alpha", "beta"))


def counted_again(answers: list[list[list[bool]]], answerable: list[bool]) -> tuple[Any, ...]:
    """The second opinion. For each question the lists of its steps, which say of each document whether it is right."""
    found = silent = 0
    reciprocal, after = 0.0, [0, 0]
    for steps, has_answer in zip(answers, answerable, strict=True):
        if not has_answer:
            silent += len(steps[-1]) == 0
            continue
        for position, step in enumerate(steps):
            if True in step:
                after[position] += 1
        if True in steps[-1]:
            found += 1
            reciprocal += 1 / (steps[-1].index(True) + 1)
    return found, silent, after, reciprocal / answerable.count(True)


def test_a_second_count_of_generated_results_agrees(home: Path) -> None:
    chance, compared = random.Random(5), 0
    for _ in range(50):
        answerable = [True, False, *(chance.random() < 0.7 for _ in range(5))]
        questions = [Question(f"q{n}", ("the right one",) if has else ()) for n, has in enumerate(answerable)]
        settings = {name: variant(retrieve={"k": number}) for number, name in enumerate("abc")}
        made: dict[tuple[str, int], list[list[bool]]] = {
            (question.query, k): [[chance.random() < 0.3 for _ in range(chance.randrange(4))] for _ in range(2)]
            for question in questions
            for k in (2, 0, 1)
        }
        current = [0]

        def as_documents(step: list[bool]) -> Any:
            return [{"id": str(n), "content": "The right one!" if right else "x"} for n, right in enumerate(step)]

        def first(query_text: str, k: int) -> Any:
            current[0] = k  # noqa: B023
            return as_documents(made[query_text, k][0])  # noqa: B023

        def second(query: str, search_results: Any) -> Any:
            return as_documents(made[query, current[0]][1])  # noqa: B023

        done = compare(home, settings, questions, functions={"retrieve": first, "rerank": second})
        for row, k in zip(done.rows, (2, 0, 1, 2), strict=True):
            expected = counted_again([made[question.query, k] for question in questions], answerable)
            assert row.found and row.silent
            assert (row.found.count, row.silent.count, list(row.found_after.values())) == expected[:3]
            assert row.rank == pytest.approx(expected[3])
            assert (row.found.of, row.silent.of) == (answerable.count(True), answerable.count(False))
            compared += 1
    assert compared == 200


# --- verdicts -----------------------------------------------------------------------------------------------


def numbered(right: Callable[[int, int], bool], empty: Callable[[int, int], bool] = lambda n, k: False) -> Any:
    """A retriever whose answers to `q7` and `n7` follow from the number in the question and from `k`."""

    def answer(query_text: str, k: int = 2) -> Any:
        number = int(query_text[1:])
        if query_text[0] == "n":
            return [] if empty(number, k) else [{"id": "x", "content": "none"}]
        return [{"id": "a", "content": f"alpha {number}. " if right(number, k) else "none"}]

    return {"retrieve": answer, "rerank": lambda query, search_results: search_results}


def questions(answerable: int, without: int = 0) -> list[Question]:
    return [Question(f"q{n}", (f"alpha {n}",)) for n in range(answerable)] + [
        Question(f"n{n}", ()) for n in range(without)
    ]


def at(k: int) -> Variant:
    return variant(retrieve={"k": k})


def test_a_variant_equal_to_the_baseline(home: Path) -> None:
    row = rows(compare(home, {"same": variant(retrieve={"k": 2})}))["same"]
    same = "it gave the same result as baseline for all 5 questions. Its settings may be the project's own by now"
    assert (row.won, row.lost, row.notes) == ([], [], [same])
    assert {(one.p, one.verdict, one.change) for one in row.against.values()} == {(1.0, "can't tell", 0.0)}


def test_only_a_variant_that_changes_nothing_at_all_is_said_to(home: Path) -> None:
    """`at(3)` finds the same in the first five questions, and in the sixth only more text."""

    def longer(query_text: str, k: int = 2) -> Any:
        return [{"id": "a", "content": "alpha " + query_text[1:] + "." * (k == 3 and query_text == "q5")}]

    target = {"retrieve": longer, "rerank": lambda query, search_results: search_results}
    for asked, told in ((4, False), (5, True), (6, False)):
        row = rows(compare(home, {"v": at(3)}, questions(asked), functions=target))["v"]
        assert any("the same result" in note for note in row.notes) == told, asked
    # Under another name the step is another one, and the result is still the same.
    more = '[stages.again]\nkind = "rerank"\ncall = "toy.search:Reranker().rerank"\n'
    more += (
        'input = { query = "query", documents = "search_results" }\n[pipelines.other]\nsteps = ["retrieve", "again"]\n'
    )
    manifest = home / "projects" / "toy.toml"
    manifest.write_text(manifest.read_text("utf-8") + more, "utf-8")
    row = rows(compare(home, {"v": variant("other")}, questions(5), functions={**target, "again": target["rerank"]}))[
        "v"
    ]
    assert any("the same result" in note for note in row.notes)


def test_a_verdict_needs_enough_changed_questions(home: Path) -> None:
    # Up to question number k the variant finds what the baseline misses.
    target = numbered(lambda n, k: n >= 10 or (k > 2 and n < k))
    three = rows(compare(home, {"v": at(3)}, questions(20), functions=target))["v"]
    assert (three.against["found"].verdict, three.against["found"].p) == ("can't tell", 0.25)
    assert three.notes == ["found: 3 questions changed, all won; it takes 6 for a verdict"]
    six = rows(compare(home, {"v": at(6)}, questions(20), functions=target))["v"]
    assert (six.against["found"].verdict, six.against["found"].p) == ("better", 0.03125)
    assert (six.against["found"].won, six.against["found"].lost, six.notes) == (6, 0, [])


def test_a_verdict_can_be_worse(home: Path) -> None:
    target = numbered(lambda n, k: k == 2 or n >= 7)
    row = rows(compare(home, {"v": at(9)}, questions(20), functions=target))["v"]
    assert (row.against["found"].verdict, row.against["found"].lost) == ("worse", 7)
    assert row.against["found"].change == pytest.approx(-7 / 20)
    both = rows(compare(home, {"v": at(9)}, questions(20), functions=numbered(lambda n, k: n > 2 or n == (k == 9))))
    assert (both["v"].against["found"].won, both["v"].against["found"].lost, both["v"].notes) == (1, 1, [])
    few = rows(compare(home, {"v": at(9)}, questions(20), functions=numbered(lambda n, k: k == 2 or n >= 1)))["v"]
    assert few.notes == ["found: 1 question changed, and was lost; it takes 6 for a verdict"]


@pytest.mark.parametrize("others", ["change nothing", "fail at once"])
def test_each_variant_asked_for_makes_a_verdict_harder(home: Path, others: str) -> None:
    target = numbered(lambda n, k: n >= 10 or (k == 6 and n < k))
    more = at(2) if others == "change nothing" else variant(retrieve={"no_such": 1})
    done = compare(home, {"v": at(6), "w": more, "x": more}, questions(20), functions=target)
    found = rows(done)["v"].against["found"]
    assert (found.p, found.verdict) == (pytest.approx(0.09375), "can't tell")
    assert rows(done)["v"].notes == ["found: 6 questions changed, all won; it takes 7 for a verdict"]


def test_a_variant_that_returns_everything_wins_and_loses(home: Path) -> None:
    """The trap from the spike."""
    target = numbered(lambda n, k: n >= 8 or k == 9, empty=lambda n, k: k == 2)
    row = rows(compare(home, {"all": at(9)}, questions(20, 12), functions=target))["all"]
    assert (row.against["found"].verdict, row.against["silent"].verdict) == ("better", "worse")
    assert len(row.won) == 8 and [case.why for case in row.lost] == ["no longer silent"] * 12
    without = compare(home, {"all": at(9)}, questions(20), functions=target)
    assert rows(without)["all"].silent is None and "silent" not in rows(without)["all"].against
    assert any("no question without an answer" in note for note in without.notes)
    with_some = compare(home, {"all": at(9)}, questions(20, 12), functions=target)
    assert not any("without an answer" in note for note in with_some.notes)


def test_much_more_text_for_a_better_result_is_said(home: Path) -> None:
    def answer(query_text: str, k: int = 2) -> Any:
        right = int(query_text[1:]) >= 8 or k > 2
        return [{"id": "a", "content": (f"alpha {query_text[1:]}. " if right else "none").ljust(100 * k)}]

    target = {"retrieve": answer, "rerank": lambda query, search_results: search_results}
    done = rows(compare(home, {"long": at(5), "longer": at(4)}, questions(20), functions=target))
    assert done["long"].against["found"].verdict == "better"
    assert done["long"].notes == ["an answer would have to read 500 characters per question instead of 200"]
    assert done["longer"].notes == []  # twice as much isn't more than twice
    all_right = {**target, "retrieve": lambda query_text, k=2: answer("q9", k)}
    longer = rows(compare(home, {"long": at(5)}, [Question("q", ("alpha 9",))], functions=all_right))["long"]
    assert longer.characters == 500 and longer.notes == []  # and it found nothing more


def test_questions_that_nothing_finds_are_pointed_out(home: Path) -> None:
    target = numbered(lambda n, k: n > 1 and k > 2)
    done = compare(home, {"v": at(9)}, questions(5, 1), functions=target)
    assert done.never_found == ["q0", "q1"]
    assert any(note.startswith("2 questions") and note.endswith('. "q0", "q1"') for note in done.notes)


def test_a_note_names_a_few_questions_and_not_all_of_a_long_one(home: Path) -> None:
    many = [Question("q" * 200, ("alpha",)), *questions(7)]
    done = compare(home, {}, many, functions={"retrieve": lambda query_text, k: []})
    (note,) = [note for note in done.notes if note.startswith("8 questions")]
    assert note.endswith(f'"{"q" * 100}\u2026", "q0", "q1", "q2", "q3" and 3 more')
    assert done.never_found[0] == "q" * 200 and len(done.never_found) == 8


# --- what goes wrong ----------------------------------------------------------------------------------------


def failing(fails: Callable[[int, int], bool]) -> Any:
    """A target that finds everything, unless it raises."""
    target = numbered(lambda n, k: True)
    answer = target["retrieve"]

    def sometimes(query_text: str, k: int = 2) -> Any:
        if fails(int(query_text[1:]), k):
            raise StageFailed("call", "RuntimeError", f"no luck with {query_text}")
        return answer(query_text, k)

    return {**target, "retrieve": sometimes}


def test_a_variant_that_fails_at_once_doesnt_stop_the_others(home: Path) -> None:
    fakes = Fakes(**failing(lambda n, k: k == 7))
    done = compare(home, {"bad": at(7), "good": at(3)}, questions(4), fakes=fakes)
    bad, good = rows(done)["bad"], rows(done)["good"]
    assert bad.failed == 1 and bad.error == '"q0": retrieve: RuntimeError during call: no luck with q0'
    assert (bad.found, bad.rank, bad.seconds, bad.results, bad.against, bad.missed) == (None, None, None, {}, {}, [])
    assert good.found and good.found.count == 4
    assert [sent["query_text"] for _, sent in fakes.calls if sent.get("k") == 7] == ["q0"]
    assert len([name for name, _ in fakes.calls if name == "retrieve"]) == 9  # 4, 1 and 4


def test_an_error_is_no_evidence_for_a_setting(home: Path) -> None:
    """The baseline fails at ten questions of which the variant finds each."""
    done = compare(home, {"v": at(3)}, questions(20), functions=failing(lambda n, k: k == 2 and n >= 10))
    baseline, row = done.rows
    assert (baseline.failed, baseline.error) == (10, '"q10": retrieve: RuntimeError during call: no luck with q10')
    assert baseline.found == Share(10, 10, pytest.approx(0.7225, abs=1e-4), 1)
    assert row.found and row.found.count == 20
    found = row.against["found"]
    assert (found.pairs, found.won, found.lost, found.verdict) == (10, 0, 0, "can't tell")
    assert row.notes == ["10 questions are left out of the comparison, since they ended in an error on one side"]


@pytest.mark.parametrize(
    ("asked", "note"),
    [
        (6, "found: 1 question changed, and was won; it takes 6 for a verdict"),
        (5, "found: 1 question changed, and was won; it takes 6 for a verdict, and only 5 were compared"),
        (1, "found: 1 question changed, and was won; it takes 6 for a verdict, and only 1 was compared"),
    ],
)
def test_too_few_questions_for_any_verdict_are_told(home: Path, asked: int, note: str) -> None:
    done = compare(home, {"v": at(3)}, questions(asked), functions=numbered(lambda n, k: n > 0 or k == 3))
    assert done.rows[1].notes == [note]


def test_one_question_with_an_error_is_told_as_one(home: Path) -> None:
    done = compare(home, {"v": at(3)}, questions(20), functions=failing(lambda n, k: k == 2 and n == 10))
    assert done.rows[1].notes == ["1 question is left out of the comparison, since it ended in an error on one side"]


def test_a_baseline_that_fails_at_the_first_question_raises_the_targets_own_error(home: Path) -> None:
    with pytest.raises(StageFailed, match="no luck with q0") as caught:
        compare(home, {"v": at(3)}, questions(4), functions=failing(lambda n, k: k == 2))
    assert caught.value.type == "RuntimeError"


def test_mistakes_are_found_before_a_process_is_started(home: Path) -> None:
    check(home, "retrieve", retrieve=retrieve)
    fakes = Fakes(retrieve=retrieve)
    wrong = {"fine": at(3), "one": variant("nope"), "two": variant(retrieve={"kk": 1})}
    with pytest.raises(InputError) as caught:
        compare(home, wrong, fakes=fakes)
    first, second = str(caught.value).splitlines()
    assert first.startswith("variant one: unknown pipeline 'nope'") and "`kk`" in second and "variant two:" in second
    assert fakes.made == []


@pytest.mark.parametrize(
    ("pipelines", "expected"),
    [
        ('[pipelines.only]\nsteps = ["generate"]\n', "no pipeline with a retrieve or rerank step. There are: only"),
        ("", "there are none"),
        ("both", "several pipelines have a retrieve or rerank step: query, full"),
    ],
)
def test_the_pipeline_can_be_left_out_only_if_there_is_one(home: Path, pipelines: str, expected: str) -> None:
    fakes = Fakes(retrieve=retrieve, rerank=rerank)
    manifest = home / "projects" / "toy.toml"
    before, _, after = manifest.read_text(encoding="utf-8").partition("[pipelines.query]")
    one = '[pipelines.query]\nsteps = ["retrieve", "rerank"]\n[pipelines.answer]\nsteps = ["generate"]\n'
    if pipelines != "both":
        manifest.write_text(before + pipelines, encoding="utf-8")
    with pytest.raises(InputError, match=expected):
        compare(home, {}, pipeline=None, fakes=fakes)
    manifest.write_text(before + one, encoding="utf-8")
    assert fakes.made == [] and compare(home, {}, pipeline=None).pipeline == "query"


def test_what_a_pipeline_needs_beyond_a_question_cant_be_given(home: Path) -> None:
    manifest = home / "projects" / "toy.toml"
    text = manifest.read_text(encoding="utf-8")
    manifest.write_text(
        text + '[pipelines.late]\nsteps = ["rerank"]\n[pipelines.judge]\nsteps = ["evaluate"]\n', "utf-8"
    )
    for pipeline, needed in (("late", "documents"), ("judge", "answer")):
        with pytest.raises(InputError, match=f"`{pipeline}` needs `{needed}`"):
            compare(home, {}, pipeline=pipeline)
    with pytest.raises(InputError, match="variant v: pipeline `late` needs `documents`"):
        compare(home, {"v": variant("late")})
    with pytest.raises(InputError, match="no questions"):
        compare(home, {}, [])


# --- answers ------------------------------------------------------------------------------------------------

ANSWERING = {"generate": lambda query, documents=None: "an answer", "evaluate": lambda answer, contexts: {"n": 1}}


def answering(home: Path, more: str = "") -> None:
    """Without `reference`, so that every question can be asked."""
    manifest = home / "projects" / "toy.toml"
    text = manifest.read_text(encoding="utf-8").replace('reference = "reference", ', "")
    manifest.write_text(text + more, encoding="utf-8")


def test_an_answer_that_is_taken_over_took_no_time(home: Path) -> None:
    """Of `open`, only n2 has the same documents as in the baseline: none. It would have been the slowest."""
    answering(home)
    fakes = Fakes(Timed, retrieve=retrieve, rerank=rerank, **ANSWERING)
    done = compare(home, {"open": OPEN}, pipeline="full", fakes=fakes)
    asked = [sent["query"] for name, sent in fakes.calls if name == "generate"]
    assert asked == ["q1", "q2", "q3", "n1", "n2", "q1", "q2", "q3", "n1"]
    assert [name for name, _ in fakes.calls].count("evaluate") == 10
    assert done.rows[1].scores == {"n": Mean(1.0, 5)}
    # Of 2, 3.5, 5 and 15.5, since the first question was cold; and of 90.5, 2, 3.5 and 5.
    assert [row.seconds for row in done.rows] == [4.25, 4.25]


def test_an_error_is_never_taken_over(home: Path) -> None:
    def generate(query: str, documents: Any = None) -> Any:
        asked.append(query)
        if query == "q2" and asked.count("q2") == 1:
            raise StageFailed("call", "RuntimeError", "CUDA out of memory")
        return "an answer"

    answering(home)
    asked: list[str] = []
    same = variant(rerank={"cut": 0.5})
    done = compare(home, {"same": same}, pipeline="full", functions={**ANSWERING, "generate": generate})
    assert [row.failed for row in done.rows] == [1, 0]
    assert asked == ["q1", "q2", "q3", "n1", "n2", "q2"]


def test_answers_that_nobody_could_judge_are_told_before_it_is_too_late(home: Path) -> None:
    own = """
[stages.own]
kind = "generate"
call = "hooks:own"
input = { query = "query" }

[pipelines.own]
steps = ["retrieve", "own"]

[pipelines.alone]
steps = ["generate"]
"""
    answering(home, own)

    def notes(pipeline: str, **variants: Variant) -> list[str]:
        functions = {**ANSWERING, "own": lambda query: {"answer": "a", "context": "alpha"}}
        done = compare(home, variants, pipeline=pipeline, functions=functions)
        return [note for note in done.notes if "judged" in note]

    def note(pipeline: str, step: str) -> str:
        return (
            f"the answers of {pipeline} can't be judged, since nothing says what the model was given: map documents in "
            f"the input of {step}, or output.given"
        )

    assert notes("query") == notes("full", other=variant("query")) == []
    assert notes("full", own=variant("own"), again=variant("own")) == [note("own", "own")]
    assert notes("own", alone=variant("alone")) == [note("own", "own"), note("alone", "generate")]
    edit(home / "projects" / "toy.toml", 'call = "hooks:own"', 'call = "hooks:own"\noutput = { given = "context" }')
    assert notes("own") == []


# --- scores -------------------------------------------------------------------------------------------------


def judge(values: Callable[[int, str], dict[str, Any]]) -> Any:
    def generate(query: str, documents: Any = None, style: str = "plain") -> Any:
        return {"answer": f"{query[1:]} {style}", "sources": [{"content": "a preview, and no quote"}]}

    def evaluate(answer: str, reference: str, contexts: Any = None) -> Any:
        number, style = answer.split()
        return values(int(number), style)

    return {**numbered(lambda n, k: True), "generate": generate, "evaluate": evaluate}


def with_references(count: int) -> list[Question]:
    return [Question(one.query, one.expect, "a reference") for one in questions(count)]


LOUD = variant(generate={"style": "loud"})


def test_scores_are_compared_too(home: Path) -> None:
    target = judge(lambda n, style: {"exact": 0.5 + (style == "loud") * 0.01 * n, "same": n})
    done = compare(home, {"loud": LOUD}, with_references(10), pipeline="full", functions=target)
    baseline, loud = done.rows
    assert baseline.scores == {"exact": Mean(0.5, 10), "same": Mean(4.5, 10)}
    assert loud.scores == {"exact": Mean(pytest.approx(0.545), 10), "same": Mean(4.5, 10)}
    assert list(loud.against) == ["found", "rank", "scores.exact", "scores.same"]
    exact = loud.against["scores.exact"]
    assert (exact.pairs, exact.won, exact.lost, exact.verdict) == (10, 9, 0, "better")
    assert exact.p == pytest.approx(2 / 2**9) and exact.change == pytest.approx(0.045)
    assert loud.against["scores.same"].verdict == "can't tell"
    # The generator returns previews of its sources, which never count as what was found.
    assert loud.found and loud.found.count == 10 and loud.found_after == {"retrieve": 10, "rerank": 10}


def test_an_answer_may_differ_where_all_numbers_are_the_same(home: Path) -> None:
    target = judge(lambda n, style: {"exact": 0.5})
    loud = compare(home, {"loud": LOUD}, with_references(5), pipeline="full", functions=target).rows[1]
    assert loud.notes == []


def test_a_score_of_which_lower_is_better(home: Path) -> None:
    def values(n: int, style: str) -> dict[str, Any]:
        return {"errors": 0.1 if style == "loud" else 0.4, "exact": 0.5}

    def loud(more: str) -> tuple[Comparison, Row]:
        manifest = home / "projects" / "toy.toml"
        manifest.write_text(plain.replace('kind = "evaluate"\n', f'kind = "evaluate"\n{more}'), "utf-8")
        done = compare(home, {"loud": LOUD}, with_references(10), pipeline="full", functions=judge(values))
        return done, done.rows[1]

    plain = (home / "projects" / "toy.toml").read_text(encoding="utf-8")
    as_it_is, turned = loud(""), loud('lower_is_better = ["errors", "typo"]\n')
    for (done, row), verdict, won, lost in ((as_it_is, "worse", 0, 10), (turned, "better", 10, 0)):
        one = row.against["scores.errors"]
        assert (one.verdict, one.won, one.lost) == (verdict, won, lost)
        assert one.change == pytest.approx(-0.3) and one.p == pytest.approx(2 / 2**10)
        assert row.scores["errors"] == Mean(pytest.approx(0.1), 10) and done.rows[0].scores["errors"].value == 0.4
        assert row.against["scores.exact"].verdict == "can't tell"
    assert (as_it_is[0].lower_is_better, turned[0].lower_is_better) == ([], ["errors"])
    assert not any("lower_is_better" in note for note in as_it_is[0].notes)
    assert "`lower_is_better` names `typo`, and no result has such a score" in turned[0].notes


def test_a_score_that_is_missing_now_and_then(home: Path) -> None:
    def values(n: int, style: str) -> dict[str, Any]:
        missing = n % 3 == 0 if style == "loud" else n == 1
        return {"exact": None if missing else 0.5, "never": None, "infinite": float("inf")}

    done = compare(home, {"loud": LOUD}, with_references(9), pipeline="full", functions=judge(values))
    baseline, loud = done.rows
    assert baseline.scores == {"exact": Mean(0.5, 8)} and loud.scores == {"exact": Mean(0.5, 6)}
    assert loud.against["scores.exact"].pairs == 5
    assert loud.notes == ["exact: 4 questions are left out of the comparison, since one side has no such score"]


def test_a_pipeline_without_documents_has_only_scores(home: Path) -> None:
    manifest = home / "projects" / "toy.toml"
    manifest.write_text(manifest.read_text("utf-8") + '[pipelines.a]\nsteps = ["generate", "evaluate"]\n', "utf-8")
    target = judge(lambda n, style: {"exact": 0.5})
    done = compare(home, {"q": variant("full")}, with_references(3), pipeline="a", functions=target)
    row, other = done.rows
    assert (row.found, row.silent, row.rank, row.documents, row.characters) == (None,) * 5
    assert (row.found_after, row.missed, row.scores) == ({}, [], {"exact": Mean(0.5, 3)})
    assert other.found and list(other.against) == ["scores.exact"]
    assert (other.won, other.lost, done.never_found) == ([], [], [])
    assert not any("without an answer" in note for note in compare(home, {}, with_references(3), pipeline="a").notes)


def test_a_question_without_the_reference_that_a_plan_needs_is_skipped_for_all(home: Path) -> None:
    target = judge(lambda n, style: {"exact": 0.5})
    check(home, "evaluate", evaluate=lambda answer, reference, contexts=None: {"exact": 1})
    some = [*with_references(3), *questions(5)[3:]]
    done = compare(home, {"full": variant("full")}, some, functions=target)
    assert (done.answerable, done.unanswerable, done.skipped) == (3, 0, 2)
    assert [len(row.results) for row in done.rows] == [3, 3]
    assert any("2 questions" in note and "reference" in note for note in done.notes)
    with pytest.raises(InputError, match="none of the 5 questions has a `reference`, which `full` needs"):
        compare(home, {}, questions(5), pipeline="full", functions=target)


def test_a_reference_goes_where_one_is_taken(home: Path) -> None:
    fakes = Fakes(**judge(lambda n, style: {"exact": 0.5}))
    compare(home, {}, with_references(1), pipeline="full", fakes=fakes)
    assert next(sent for name, sent in fakes.calls if name == "evaluate")["reference"] == "a reference"


# --- order, time and the end --------------------------------------------------------------------------------


def test_the_order_saves_processes(home: Path) -> None:
    seen: list[tuple[str, int, int]] = []
    environment = variant(env={"MODE": "other"})
    settings = {"e": environment, "a": at(1), "f": environment, "b": at(3)}
    fakes = Fakes(retrieve=retrieve, rerank=rerank)
    done = compare(home, settings, fakes=fakes, progress=lambda *step: seen.append(step))
    assert [row.name for row in done.rows] == ["baseline", "a", "b", "e", "f"]
    assert seen == [(row.name, number, 5) for row in done.rows for number in range(1, 6)]
    assert len(fakes.made) == 2


class Clock:
    """Stands in for the time: each question takes ten seconds."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = 1000.0
        monkeypatch.setattr("lyra.measure.monotonic", lambda: self.now)

    def target(self) -> Any:
        found = numbered(lambda n, k: True)

        def slow(query_text: str, k: int = 2) -> Any:
            self.now += 10
            return found["retrieve"](query_text, k)

        return {**found, "retrieve": slow}


def test_rows_that_the_time_doesnt_reach_are_named(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clock, settings = Clock(monkeypatch), {"one": at(3), "two": at(4), "three": at(5)}
    done = compare(home, settings, questions(4), functions=clock.target(), limit_s=95)
    assert [row.name for row in done.rows] == ["baseline", "one"] and done.unfinished == ["two", "three"]
    assert len(rows(done)["one"].results) == 4
    assert clock.now == 1100  # the tenth question was started at 90 s
    assert any("95 s" in note and "`lyra compare`" in note for note in done.notes)
    clock.now = 0
    assert compare(home, settings, questions(4), functions=clock.target(), limit_s=160).unfinished == []


def test_a_variant_that_the_time_doesnt_reach_was_asked_for_too(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Six questions won would be a verdict for one variant. Here it's one of three, and the only one that is done."""
    clock = Clock(monkeypatch)
    target = numbered(lambda n, k: k == 3)

    def slow(query_text: str, k: int = 2) -> Any:
        clock.now += 10
        return target["retrieve"](query_text, k)

    done = compare(
        home,
        {"one": at(3), "two": at(4), "three": at(5)},
        questions(6),
        functions={**target, "retrieve": slow},
        limit_s=125,
    )
    assert done.unfinished == ["two", "three"]
    one = done.rows[1].against["found"]
    assert (one.won, one.p, one.verdict) == (6, pytest.approx(3 * 2 / 2**6), "can't tell")


def test_a_baseline_that_the_time_doesnt_reach(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Clock(monkeypatch)
    with pytest.raises(LyraError) as caught:
        compare(home, {"one": at(3)}, questions(8), functions=clock.target(), limit_s=25)
    text = str(caught.value)
    assert all(part in text for part in ["3 of 8", "10.0 s", "25 s", "`lyra compare", "`stop_project`"]), text


@pytest.mark.parametrize("when", ["baseline", "one"])
def test_a_stop_ends_a_comparison_as_the_time_does(home: Path, when: str) -> None:
    engine = Engine(home, Fakes(**numbered(lambda n, k: True)))

    def stop(row: str, done: int, total: int) -> None:
        if (row, done) == (when, 2):
            engine.stop("toy")

    settings = {"one": at(3), "two": at(4)}
    if when == "baseline":
        with pytest.raises(TrialStopped, match="2 of 4"):
            measure(engine, "toy", "query", settings, questions(4), progress=stop)
    else:
        done = measure(engine, "toy", "query", settings, questions(4), progress=stop)
        assert [row.name for row in done.rows] == ["baseline"] and done.unfinished == ["one", "two"]
        assert any("stopped" in note for note in done.notes)
    assert engine.run_stage("toy", "retrieve", {"query": "q1"}).output.documents


def test_what_progress_raises_ends_the_comparison(home: Path) -> None:
    class Cancelled(Exception):
        pass

    def cancel(row: str, done: int, total: int) -> None:
        if done == 3:
            raise Cancelled

    fakes = Fakes(**numbered(lambda n, k: True))
    engine = Engine(home, fakes)
    with pytest.raises(Cancelled):
        measure(engine, "toy", "query", {"one": at(3)}, questions(8), progress=cancel)
    assert len([name for name, _ in fakes.calls if name == "retrieve"]) == 3
    assert engine.run_stage("toy", "retrieve", {"query": "q1"}).output.documents


def test_a_project_that_is_in_use(home: Path) -> None:
    engine = Engine(home, Fakes())
    with engine.trial("toy"), pytest.raises(WorkerError, match="a comparison is running"):
        measure(engine, "toy", "query", {}, FIVE)


def test_warnings_are_passed_on_once(home: Path) -> None:
    check(home, "rerank", rerank=rerank)
    done = compare(home, {"open": OPEN, "strict": STRICT})
    (warning,) = [note for note in done.notes if "never been checked" in note]
    assert "toy.retrieve" in warning


def test_many_different_warnings_are_cut(home: Path) -> None:
    class Talkative(Fake):
        def __init__(self, manifest: Manifest, functions: dict[str, Any]) -> None:
            super().__init__(manifest, functions)

        def call(self, *given: Any) -> StageOutput:
            output = super().call(*given)
            return output.model_copy(update={"warnings": [f"odd: {len(self.calls)}"]})

    fakes = Fakes(Talkative, retrieve=retrieve, rerank=rerank)
    check(home, "retrieve", "rerank", retrieve=retrieve, rerank=rerank)
    notes = compare(home, {"open": OPEN}, fakes=fakes).notes
    assert [note for note in notes if "odd" in note] == [f"odd: {n}" for n in range(1, 11)]
    assert "10 more warnings like these" in notes


# --- against a saved result ---------------------------------------------------------------------------------


def saved(home: Path, questions: list[Question], target: Any, **more: Any) -> Any:
    save(home, "toy", "old", compare(home, {}, questions, functions=target, restart=True, **more), replace=True)
    return load(home, "toy", "old")


def test_nothing_changed_since(home: Path) -> None:
    before = saved(home, FIVE, {})
    done = compare(home, {}, before=before)
    first, now = done.rows
    assert (first.name, now.name, done.against) == ("before", "now", "old")
    assert (now.won, now.lost, now.notes) == ([], [], []) and now.results.keys() == first.results.keys()
    assert [result.ranks for result in now.results.values()] == [result.ranks for result in first.results.values()]
    assert (first.found, first.silent, first.rank, first.characters) == (
        now.found,
        now.silent,
        now.rank,
        now.characters,
    )
    assert (first.pipeline, first.steps, first.args, first.env) == (now.pipeline, now.steps, now.args, now.env)
    assert first.against == {} and set(now.against) == {"found", "silent", "rank"}
    assert not any("then" in note for note in done.notes)


def test_now_and_every_variant_are_judged_against_before(home: Path) -> None:
    """Six questions won would be a verdict for one test. Here it's one of three."""
    before = saved(home, questions(20), numbered(lambda n, k: n >= 6))
    target = numbered(lambda n, k: n >= 6 or k < 5)
    done = compare(home, {"same": at(2), "worse": at(5)}, questions(20), functions=target, before=before)
    assert [row.name for row in done.rows] == ["before", "now", "same", "worse"]
    row = rows(done)
    for name in ("now", "same"):
        found = row[name].against["found"]
        assert (found.won, found.p, found.verdict) == (6, pytest.approx(0.09375), "can't tell")
        assert row[name].notes == ["found: 6 questions changed, all won; it takes 7 for a verdict"]
    assert (row["worse"].against["found"].won, row["worse"].against["found"].lost) == (0, 0)


def test_before_and_restart_start_the_process_anew(home: Path) -> None:
    before = saved(home, FIVE, {})
    for more, processes in (({"before": before}, 2), ({"restart": True}, 2), ({}, 1)):
        fakes = Fakes(retrieve=retrieve, rerank=rerank)
        engine = Engine(home, fakes)
        engine.run_stage("toy", "retrieve", {"query": "q1"})
        measure(engine, "toy", "query", {}, FIVE, **more)
        assert len(fakes.made) == processes


def test_only_questions_that_both_sides_have_count(home: Path) -> None:
    before = saved(home, FIVE, {})
    edited = Question("q2", ("Alpha 1",))
    now = [FIVE[0], edited, *FIVE[2:4], Question("q3", ("another",)), Question("n2", (), "with a reference")]
    fakes = Fakes(retrieve=retrieve, rerank=rerank)
    done = compare(home, {"open": OPEN}, now, fakes=fakes, before=before)
    assert (done.answerable, done.unanswerable) == (2, 1)
    assert [len(row.results) for row in done.rows] == [3, 3, 3]
    first = done.rows[0]
    assert first.found and (first.found.count, first.found.of) == (1, 2) and first.rank == 0.5
    assert first.documents == pytest.approx(4 / 3)
    assert (
        "3 questions of the set aren't in `old`, and 2 questions of `old` aren't in the set any more; "
        "only the others were compared"
    ) in done.notes
    assert {sent["query_text"] for name, sent in fakes.calls if name == "retrieve"} == {"q1", "q3", "n1"}


def test_a_measure_whose_only_question_failed_isnt_called_gone(home: Path) -> None:
    before = saved(home, [FIVE[0], FIVE[3]], {})

    def broken(query_text: str, k: int = 2) -> Any:
        if query_text == "n1":
            raise StageFailed("call", "RuntimeError", "no such word", "")
        return retrieve(query_text, k)

    done = compare(home, {}, [FIVE[0], FIVE[3]], before=before, functions={"retrieve": broken})
    assert done.rows[1].failed == 1 and done.rows[1].silent is None
    assert not [note for note in done.notes if "`silent`" in note], done.notes


def test_without_a_common_question_nothing_runs(home: Path) -> None:
    before = saved(home, FIVE[:2], {})
    fakes = Fakes(retrieve=retrieve, rerank=rerank)
    with pytest.raises(InputError, match="'old' has none of the questions.*Known: old"):
        compare(home, {}, FIVE[2:], fakes=fakes, before=before)
    assert fakes.made == []


def test_what_differs_from_before_is_said(home: Path) -> None:
    before = saved(home, FIVE, {}).model_copy(update={"commit": "abc1234"})
    manifest = home / "projects" / "toy.toml"
    edit(manifest, "args = { k = 2 }", "args = { k = 3, deep = true }")
    edit(manifest, 'steps = ["retrieve", "rerank"]\n', 'steps = ["retrieve"]\n')
    edit(manifest, "env = {", 'env = { MODE = "x",')
    target = {"retrieve": lambda query_text, k, deep: retrieve(query_text, k)}
    done = compare(home, {}, before=before, functions=target)
    changes = [note for note in done.notes if " then, " in note]
    assert changes == [
        f"commit: abc1234 then, {done.commit} now",
        "steps: retrieve, rerank then, retrieve now",
        "retrieve.k: 2 then, 3 now",
        "retrieve.deep: not set then, True now",
        "environment: TOY_COUNTER then, MODE, TOY_COUNTER now",
    ]


def test_quotes_that_vanished_may_have_been_cut_in_two(home: Path) -> None:
    before = saved(home, FIVE, {})

    def cut(query_text: str, k: int = 2) -> Any:
        found = retrieve(query_text, k)
        return (
            found
            if query_text != "q1"
            else [{"id": "a", "content": "alph", "score": 1}, {"id": "b", "content": "a 1234", "score": 1}]
        )

    done = compare(home, {}, before=before, functions={"retrieve": cut})
    assert done.rows[1].lost == [Case("q1", "found", "retrieve never found it")]
    (note,) = [note for note in done.notes if "shorter" in note]
    assert note.startswith("1 question") and '"q1"' in note and "`before`" in note
    # One that a later step drops is still there.
    dropped = compare(home, {}, before=before, functions={"rerank": lambda query, search_results: []})
    assert len(dropped.rows[1].lost) == 2 and not any("shorter" in note for note in dropped.notes)


def test_the_result_compared_against_isnt_replaced_by_the_run_it_judged(home: Path) -> None:
    before = saved(home, FIVE, {})
    file = home / "results" / "toy" / "old.json"
    bytes_before = file.read_bytes()
    done = compare(home, {}, before=before)
    with pytest.raises(InputError, match="'old' is what this run is compared with"):
        save(home, "toy", "old", done, replace=True)
    with pytest.raises(InputError, match="'old' is what this run is compared with"):
        may_save(home, "toy", "old", replace=True, against="old")
    assert file.read_bytes() == bytes_before
    save(home, "toy", "new", done)
    assert load(home, "toy", "new").results.keys() == done.rows[1].results.keys()


def test_a_baseline_that_fails_now_raises_its_own_error(home: Path) -> None:
    before = saved(home, questions(4), numbered(lambda n, k: True))
    with pytest.raises(StageFailed, match="no luck with q0"):
        compare(home, {}, questions(4), functions=failing(lambda n, k: True), before=before)
