"""What a judge gets of a run, and which labels are taken from it. No model judges here: the labels are made up.

How good Claude is as a judge is measured by `scripts/judge_check.py`. That writing labels survives a process that is
killed, and two judges at once, is in `tests/integration/test_answers_kept.py`.
"""

from __future__ import annotations

import json
import math
import random
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from lyra.answers import About, Asked, Fingerprint, Line, Row, Run
from lyra.errors import InputError
from lyra.judging import (
    BATCH_CHARS,
    RULES,
    Addition,
    Judging,
    Label,
    Shown,
    cost,
    find_words,
    has_words,
    make_batches,
    open_judging,
)
from lyra.questions import Question
from lyra.results import Result

RUN = "20261231-120000-abcd"


def about(rows: list[str], questions: list[Question], runs: int = 1, seed: int = 1) -> About:
    return About(
        id=RUN,
        at=datetime(2026, 12, 31, 12, tzinfo=UTC),
        lyra="0.4.0",
        commit=None,
        pipeline="full",
        fingerprint=Fingerprint(parts={}, rows={}, files=None),
        rows=[Row(name=name, pipeline="full", steps=["generate"], args={}, env=[]) for name in rows],
        questions=[Asked(query=one.query, expect=one.expect) for one in questions],
        runs=runs,
        seed=seed,
    )


def questions(count: int) -> list[Question]:
    return [Question(f"question {n}?", (f"expected of {n}",) if n % 4 else ()) for n in range(count)]


def a_run(folder: Path, answers: dict[str, list[list[tuple[str, list[str] | None]]]], seed: int = 1) -> Run:
    """By row, for each question, its answers with what was given for each. Only what the judge adds is on the disk."""
    folder.mkdir(parents=True, exist_ok=True)
    first = next(iter(answers.values()))
    asked = questions(len(first))
    lines: dict[tuple[str, str, int], Line] = {}
    texts: dict[str, str] = {}  # by an id, as in `given.jsonl`; here each text is its own
    for row, by_question in answers.items():
        for question, several in zip(asked, by_question, strict=True):
            for number, (answer, given) in enumerate(several, 1):
                result = Result({}, None, None, {}, None)
                texts |= {text: text for text in given or []}
                lines[row, question.key, number] = Line(
                    row=row, question=question.key, number=number, result=result, answer=answer, given=given
                )
    return Run(folder, about(list(answers), asked, max(map(len, first), default=1), seed), lines, texts)


def simple(folder: Path, count: int = 12, rows: tuple[str, ...] = ("baseline", "strict")) -> Run:
    return a_run(folder, {row: [[(f"{row} says {n}.", [f"text for {row} {n}"])] for n in range(count)] for row in rows})


def right(id: str, words: str = "says", *additions: Addition) -> Label:
    return Label(id=id, does="right", words=words, additions=list(additions))


def label_all(judging: Judging, label: Callable[[str, str], Label] = lambda id, answer: right(id)) -> Judging:
    for number in list(judging.left):
        for shown in judging.show(number):
            judging = judging.add([label(one.id, one.answer) for one in shown.answers])[0]
    return judging


# --- batches ------------------------------------------------------------------------------------------------------


def generated(folder: Path, seed: int) -> Run:
    chance = random.Random(seed)
    rows = [f"row{n}" for n in range(chance.randint(1, 4))]
    count = chance.choice([0, 1, 5, 9, 10, 40, 200])
    runs = chance.choice([1, 1, 2, 5])
    long = chance.random() < 0.3 and count <= 40

    def text() -> str:
        length = chance.choice([0, 10, 300, 3000, *([100_000] if long and chance.random() < 0.2 else [])])
        return "".join(chance.choice(["word ", "Käse\n", "日本語", "49.5 "]) for _ in range(length // 5))

    answers: dict[str, list[list[tuple[str, list[str] | None]]]] = {row: [] for row in rows}
    for _ in range(count):
        for place, row in enumerate(rows):
            if place and chance.random() < 1 / 3:
                answers[row].append(answers[rows[0]][-1])
                continue
            given = [text() for _ in range(chance.randint(0, 3))]
            answers[row].append([(text(), given if chance.random() < 0.9 else [text()]) for _ in range(runs)])
    return a_run(folder, answers, seed)


@pytest.mark.parametrize("seed", range(40))
def test_batches_of_any_run(tmp_path: Path, seed: int) -> None:
    run = generated(tmp_path / "one", seed)
    batches = make_batches(run)
    assert batches == make_batches(run)  # the seed decides, and nothing else
    items = {
        (line.question, line.answer, tuple(line.given or [])) for line in run.lines.values() if line.answer.strip()
    }

    def key(item: Any) -> Any:
        line = run.lines[item.row, item.question, item.number]
        return line.question, line.answer, tuple(line.given or [])

    first = [(key(item), number) for number, batch in enumerate(batches) for item in batch if item.again is None]
    again = [(key(item), number) for number, batch in enumerate(batches) for item in batch if item.again]
    assert Counter(one for one, _ in first) == Counter(items)
    assert len({one for one, _ in again}) == len(again) == (math.ceil(len(items) / 10) if len(items) >= 10 else 0)
    assert all(number > dict(first)[one] for one, number in again)
    ids = [item.id for batch in batches for item in batch]
    assert len(set(ids)) == len(ids) and all(len(id) == 6 and id.isascii() and id.isalnum() for id in ids)
    if len(items) >= 10:
        assert len(batches) >= 2

    judging = Judging(run, batches, [])
    for number, batch in enumerate(batches, 1):
        assert batch, "an empty batch"
        rows_by_question: dict[str, set[str]] = {}
        for item in batch:
            rows_by_question.setdefault(item.question, set()).add(item.row)
        assert all(len(rows) == 1 for rows in rows_by_question.values())
        shown = judging.show(number)
        texts = [
            part for one in shown for part in (one.question, *one.expected, one.given, *(a.answer for a in one.answers))
        ]
        assert sum(map(cost, texts)) <= BATCH_CHARS * 1.01
        for one in shown:
            whole = [one, *(judging.show_item(one.answers[0].id, part) for part in range(2, one.parts + 1))]
            for answer in one.answers:
                item = next(item for item in batch if item.id == answer.id)
                line = run.lines[item.row, item.question, item.number]
                question = next(q for q in run.questions if q.key == item.question)
                assert "".join(part.question for part in whole) == question.query
                assert "".join(text for part in whole for text in part.expected) == "".join(question.expect)
                assert "".join(part.given for part in whole) == "\n\n".join(run.given(line) or [])
                pieces = [text.answer for part in whole for text in part.answers if text.id == answer.id]
                assert "".join(pieces) == line.answer


@pytest.mark.parametrize(("count", "repeats"), [(9, 0), (10, 1), (11, 2), (151, 16)])
def test_one_answer_in_ten_comes_twice(tmp_path: Path, count: int, repeats: int) -> None:
    batches = make_batches(simple(tmp_path, count, ("baseline",)))
    assert sum(item.again is not None for batch in batches for item in batch) == repeats


@pytest.mark.parametrize(
    ("text", "expected"), [("", 0), ("Käse – “5”\n", 11), ("日本語", 12), ("a日", 5), ("Кот", 12), ("Tiếng Việt", 10)]
)
def test_letters_outside_of_latin_script_cost_four_times_as_much(text: str, expected: int) -> None:
    assert cost(text) == expected


def test_what_was_given_comes_once_for_the_answers_of_a_row_to_a_question(tmp_path: Path) -> None:
    given = ["a passage"]
    run = a_run(
        tmp_path,
        {"a": [[("one", given), ("two", given), ("three", ["another"])]], "b": [[("one", given), ("four", given)]]},
    )
    judging = Judging(run, make_batches(run), [])
    seen = [sorted((one.given, sorted(a.answer for a in one.answers)) for one in judging.show(n)) for n in judging.left]
    # `b` gave the first answer too, which counts as one of `a`; its other one may not lie beside those of `a`.
    assert sorted(seen) == [[("a passage", ["four"])], [("a passage", ["one", "two"]), ("another", ["three"])]]


def test_a_judge_cant_tell_where_an_answer_comes_from(tmp_path: Path) -> None:
    folder = tmp_path / "runs" / RUN
    run = simple(folder, 30, ("before", "zebra-setting"))
    lines = {key: line.model_copy(update={"answer": f"It says {key[1]}."}) for key, line in run.lines.items()}
    lines = {
        key: line.model_copy(update={"answer": line.answer + "!" * (key[0] == "before")}) for key, line in lines.items()
    }
    run = Run(folder, run.about, lines, {one: "the text" for line in lines.values() for one in line.given or []})
    judging = open_judging(run)
    shown = [one for number in judging.left for one in judging.show(number)]
    text = json.dumps([asdict(one) for one in shown])
    assert len(shown) == 66 and not any(
        word in text for word in ("zebra", "before", RUN, "full", "abcd", "rank", "score")
    )


def test_an_empty_answer_needs_no_judge(tmp_path: Path) -> None:
    run = a_run(tmp_path, {"baseline": [[(" \n", ["text"])], [("", [])], [("something", [])]]})
    judging = open_judging(run)
    assert [a.answer for one in judging.show(1) for a in one.answers] == ["something"] and judging.left == [1]
    lines = list(run.lines.values())
    assert [(one.by, one.label.does) for line in lines if (one := judging.label(line))] == [("lyra", "wrong")] * 2


def test_an_answer_that_nobody_knows_the_given_text_of_isnt_judged(tmp_path: Path) -> None:
    run = a_run(tmp_path, {"baseline": [[("one", None)], [("two", ["text"])]]})
    judging = open_judging(run)
    assert [a.answer for one in judging.show(1) for a in one.answers] == ["two"]
    assert judging.label(next(iter(run.lines.values()))) is None


def test_answers_that_come_later_are_added_as_further_batches(tmp_path: Path) -> None:
    run = simple(tmp_path, 12, ("baseline",))
    late = run.questions[3].key
    line = run.lines.pop(("baseline", late, 1))
    judging = label_all(open_judging(run))
    assert judging.left == [] and judging.all_judged
    run.lines["baseline", late, 1] = line
    more = open_judging(run)
    assert more.batches[:-1] == judging.batches and more.left == [len(more.batches)] and not more.all_judged
    assert [a.answer for one in more.show(more.left[0]) for a in one.answers] == [line.answer]
    assert open_judging(run).batches == more.batches


# --- the words ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("words", "answer", "there"),
    [
        ("$", "It costs $40", True),
        ("$", "It costs 40", False),
        ("$40", "It costs $40.", True),
        ("a month", "40 a\nmonth", True),
        ("40", "It is **40** euros", True),
        ("**40** euros", "It is 40 euros", True),
        ("set `k`", "set k to 3", True),
        ("it’s the “best” one", 'it\'s the "best" one', True),
        ("2–3 days", "in 2-3 days", True),
        ("It costs", "It costs 40", True),
        ("80%", "about 80 %", True),
        ("80%", "about 80", False),
        ("Größe", "die GröBe", False),
        ("Gro\u0308ße", "die Größe", True),
        ("tokens", "set max_tokens", True),
        ("4", "40", False),
        ("0", "40", False),
        ("cost", "it costs", False),
        ("costs", "costs", True),
        ("it costs", "It costs 40", False),
        ("-3", "3 degrees", False),
        ("3", "-3 degrees", True),
        ("15", "1 5", False),
        ("the documents say", "The document says", False),
        ("costs ... month", "costs 40 a month", False),
        ("料金", "この料金は高い", True),
        ("wait… no", "wait... no", True),
        # A footnote's number that has run into the word, as models write them.
        ("and vegetables", "crops and vegetables1. Corn is", True),
        ("prohibiting it", "signed legislation prohibiting it12.", True),
        ("vegetables", "vegetables1a", False),
        ("vegetable", "vegetables1", False),
        ("vitamin B", "vitamin B12", False),
        ("GPT", "GPT4", False),
        ("in 1971", "in 19711.", False),
        # Vowel signs are parts of the word that they stand in.
        ("\u0930\u093e\u092e", "\u0936\u094d\u0930\u0940 \u0930\u093e\u092e, \u0939\u0948", True),
        ("\u0930\u093e\u092e", "\u0930\u093e\u092e\u093e\u092f\u0923 \u0939\u0948", False),
        ("\u092f\u0923", "\u0930\u093e\u092e\u093e\u092f\u0923", False),
        ("\u0915\u0940", "\u0915\u0940\u092e\u0924 40", False),
        ("\u0915\u0940\u092e\u0924", "**\u0915\u0940\u092e\u0924** 40", True),
        ("5", "5\ufe0f\u20e3 stars", True),
        ("\u0e14\u0e35", "\u0e14\u0e35\u0e21\u0e32\u0e01", True),
    ],
)
def test_words_are_looked_for_in_the_answer(words: str, answer: str, there: bool) -> None:
    assert has_words(answer, words) is there


PIECES = [
    "40",
    "$",
    "%",
    "a",
    "month",
    "Größe",
    "日本",
    "max_tokens",
    "C#",
    "-3",
    "4.90",
    "**",
    "`",
    "_",
    "#",
    ">",
    "|",
]
PIECES += [" ", " ", " ", "\n", "\n\n", "- ", "~~", "\\$", "“", "’", "–", "…", ".", ",", "(", ")", "/", "🙂", "²"]


@pytest.mark.parametrize("seed", range(30))
def test_what_is_copied_from_an_answer_is_found_and_what_is_changed_isnt(seed: int) -> None:
    chance = random.Random(seed)
    for _ in range(100):
        answer = "".join(chance.choice(PIECES) for _ in range(chance.randint(1, 25)))
        start, end = sorted(chance.choices(range(len(answer) + 1), k=2))
        words = answer[start:end]
        in_a_word = any(0 < cut < len(answer) and answer[cut - 1 : cut + 1].isalnum() for cut in (start, end))
        if not any(char.isalnum() or char in "$%" for char in words) or in_a_word or "~" in words:
            continue
        assert any(answer[one:two].strip() in words for one, two in find_words(answer, words)), (answer, words)
        assert not has_words(answer, words + " Z") and not has_words(answer, "€" + words)
        place = chance.choice([n for n, char in enumerate(words) if char.isalnum() or char in "$%"])
        assert not has_words(answer, words[:place] + "Z" + words[place + 1 :])


@pytest.mark.parametrize(
    ("words", "answer", "found"),
    [
        ("40 euros", "It is **40** euros.", ["40** euros"]),
        ("**40** euros", "It is 40 euros.", ["40 euros"]),
        ("a month", "40 a\r\n  month", ["a\r\n  month"]),
        ("40", "40 now, 140 then, **40** later", ["40", "40"]),
        ("wait... no", "so wait… no more", ["wait… no"]),
        ("die Größe", "e\u0301 die Gro\u0308ße", ["die Gro\u0308ße"]),
        ("x\u0327\u0308", "ax x\u0308\u0327.", ["x\u0308\u0327"]),
        ("각 2", "\u1100\u1161\u11a8 2", ["\u1100\u1161\u11a8 2"]),
        ("Lang\u00adsam", "sehr Lang\u00adsam.", ["Lang\u00adsam"]),
        ("料金", "**この**料金は", ["料金"]),
        ("50", "40", []),
        ("", "40", []),
    ],
)
def test_where_the_words_are(words: str, answer: str, found: list[str]) -> None:
    assert [answer[start:end] for start, end in find_words(answer, words)] == found


# --- labels ------------------------------------------------------------------------------------------------------


@pytest.fixture
def judging(tmp_path: Path) -> Judging:
    return open_judging(simple(tmp_path, 12, ("baseline",)))


def ids(judging: Judging) -> list[str]:
    return [item.id for batch in judging.batches for item in batch if item.again is None]


def on_disk(judging: Judging) -> bytes:
    file = judging.run.folder / "labels.jsonl"
    return file.read_bytes() if file.exists() else b""


def test_a_label_is_kept_with_its_words(judging: Judging) -> None:
    first, second, third, *_ = ids(judging)
    given = [
        right(first, "baseline", Addition(words="says", serious=True), Addition(words="baseline says", serious=False)),
        Label(id=second, does="wrong", words="what the judge would have liked"),
        Label(id=third, does="not_there", words="says"),
    ]
    after, left_out = judging.add(given)
    assert left_out == []
    assert on_disk(judging).count(b"\n") == 1  # one line for the call, so a stop can't leave a part of it
    for reading in (after, open_judging(judging.run)):
        seen = {one.id: one for line in judging.run.lines.values() if (one := reading.label(line))}
        assert seen[first].by == "judge" and seen[first].label == given[0]
        assert (seen[second].label.does, seen[second].label.words) == ("wrong", "")  # what is missing can't be quoted
        assert seen[third].label.does == "not_there" and len(seen) == 3
        assert reading.asked == 14 and reading.done == 3


@pytest.mark.parametrize(
    ("wrong", "told"),
    [
        ({"words": "says nothing"}, 'the answer has no "says nothing"'),
        ({"words": " "}, "`words` is missing"),
        ({"does": "not_there", "words": ""}, "`words` is missing"),
        ({"does": "maybe"}, "`does` is 'maybe', and can be right, wrong or not_there"),
        ({"additions": [{"words": "sell", "serious": True}]}, 'the answer has no "sell"'),
        ({"additions": [{"words": "", "serious": True}]}, "an addition has no `words`"),
        ({"id": "zzzzzz"}, "zzzzzz: there is no such answer"),
    ],
)
def test_a_wrong_label_is_refused_with_the_whole_call(judging: Judging, wrong: dict[str, Any], told: str) -> None:
    first, second, *_ = ids(judging)
    bad = Label.model_validate({"id": second, "does": "right", "words": "says", **wrong})
    with pytest.raises(InputError) as caught:
        judging.add([right(first), bad])
    assert told in str(caught.value) and "nothing was written" in str(caught.value)
    assert on_disk(judging) == b""


def test_all_that_is_wrong_is_told_at_once(judging: Judging) -> None:
    first, second, third, *_ = ids(judging)
    labels = [
        right(first, "nowhere", Addition(words="neither", serious=False)),
        right(second),
        right(second),
        Label(id=third, does="yes"),
        right("zzzzzz"),
    ]
    with pytest.raises(InputError) as caught:
        judging.add(labels)
    expected = ['"nowhere"', '"neither"', f"{second}: it is in the call twice", "`does` is 'yes'", "zzzzzz"]
    assert all(part in str(caught.value) for part in expected), str(caught.value)
    assert on_disk(judging) == b""


def test_the_first_label_of_a_judge_counts(judging: Judging) -> None:
    first, second, *_ = ids(judging)
    judging = judging.add([right(first)])[0]
    written = on_disk(judging)
    again, left_out = judging.add([right(first)])
    assert left_out == [first] and on_disk(again) == written
    after, left_out = judging.add([Label(id=first, does="wrong"), right(second)])
    assert left_out == [first] and after.done == 2
    assert after.show_item(first).label.label.does == "right"


def test_the_users_label_takes_the_place_of_the_judges(judging: Judging) -> None:
    repeated = next(item for batch in judging.batches for item in batch if item.again)
    first = repeated.again
    assert first
    judging = judging.add([Label(id=first, does="wrong")])[0]
    judging = judging.add([right(repeated.id, "baseline")], by_user=True)[0]  # the id of the repeat means its item
    assert (now := judging.show_item(first).label) and (now.by, now.label.words) == ("user", "baseline")
    judging, left_out = judging.add([Label(id=first, does="not_there", words="says")], by_user=True)
    assert left_out == [] and judging.users == 1
    assert (now := judging.show_item(first).label) and now.label.does == "not_there"
    judging = judging.add([right(repeated.id)])[0]
    assert (now := judging.show_item(first).label) and now.by == "user"
    kept = [one for line in on_disk(judging).splitlines() for one in json.loads(line)["labels"]]
    assert [one["does"] for one in kept] == ["wrong", "right", "not_there", "right"]
    with pytest.raises(InputError, match="has no"):
        judging.add([right(first, "nowhere")], by_user=True)


def test_an_answer_that_the_user_has_labelled_waits_for_nobody(judging: Judging) -> None:
    repeated = next(item for batch in judging.batches for item in batch if item.again)
    assert repeated.again
    after = judging.add([right(repeated.again)], by_user=True)[0]
    assert after.done == judging.done + 2  # its repeat has nothing left to show either
    assert label_all(after).agreement == (1, 1)


def test_how_often_the_judge_agreed_with_itself(tmp_path: Path) -> None:
    """Four of 32 come twice: one the same in all, one with another small addition only, one serious only once, one with
    another `does`."""
    judging = open_judging(simple(tmp_path, 32, ("baseline",)))
    twice = [item for batch in judging.batches for item in batch if item.again]
    assert len(twice) == 4 and judging.agreement == (0, 0)
    small, serious = Addition(words="says", serious=False), Addition(words="says", serious=True)
    seconds = [right("x"), right("x", "says", small), right("x", "says", serious), Label(id="x", does="wrong")]
    special = {item.id: one.model_copy(update={"id": item.id}) for item, one in zip(twice, seconds, strict=True)}
    done = label_all(judging, lambda id, answer: special.get(id, right(id)))
    assert done.all_judged and done.agreement == (2, 4)
    changed = done.add([Label(id=twice[0].again or "", does="wrong")], by_user=True)[0]
    assert changed.agreement == (2, 4)  # it is about the judge


def test_a_judge_that_doesnt_read_is_noticed(tmp_path: Path) -> None:
    small = Addition(words="says", serious=False)

    def doubts(name: str, count: int, label: Callable[[str, str], Label]) -> list[str]:
        return label_all(open_judging(simple(tmp_path / name, count, ("baseline",))), label).doubts()

    alike, nothing_added = doubts("a", 20, lambda id, answer: right(id))
    assert "all 20 answers got the same `does`, right" in alike and "not one addition" in nothing_added
    assert doubts("b", 19, lambda id, answer: right(id)) == []
    one_adds = doubts("c", 20, lambda id, answer: right(id, "says", *([small] if answer.endswith(" 7.") else [])))
    assert len(one_adds) == 1 and "the same `does`" in one_adds[0]
    differs = lambda id, answer: Label(id=id, does="wrong") if answer.endswith(" 7.") else right(id, "says", small)  # noqa: E731
    assert doubts("d", 20, differs) == []


# --- long texts ---------------------------------------------------------------------------------------------------


def test_a_label_for_a_long_answer_needs_the_end_of_every_part(tmp_path: Path) -> None:
    long = "A sentence of the text. " * 2000
    run = a_run(tmp_path, {"baseline": [[("It says so.", [long])], [("short", ["text"])]]})
    judging = open_judging(run)
    shown = next(one for number in judging.left for one in judging.show(number) if one.parts > 1)
    id = shown.answers[0].id
    assert shown.parts == 3 and shown.part == 1
    parts: list[Shown] = [judging.show_item(id, part) for part in (1, 2, 3)]
    codes = [part.code for part in parts]
    assert parts[0] == shown and len(set(codes)) == 3 and all(len(code) == 4 and code.isalpha() for code in codes)
    label = right(id)
    for missing in ([], codes[:2], [*codes[:2], "zzzz"], codes[1:]):
        with pytest.raises(InputError, match=f"{id}: the code at the end of part"):
            judging.add([label.model_copy(update={"parts": missing})])
    for wrong in (0, 4):
        with pytest.raises(InputError, match="it has 3 parts"):
            judging.show_item(id, wrong)
    assert judging.add([label.model_copy(update={"parts": codes[::-1]})])[0].done == 1
    assert judging.add([label], by_user=True)[0].done == 1  # the user has read it elsewhere
    assert next(one for number in judging.left for one in judging.show(number) if one.parts == 1).code == ""


# --- the files ----------------------------------------------------------------------------------------------------


def test_files_of_the_judge_that_make_no_sense(judging: Judging) -> None:
    first, *_ = ids(judging)
    judging.add([right(first)])
    file = judging.run.folder / "labels.jsonl"
    whole = file.read_bytes()
    file.write_bytes(whole + whole[:-20])  # a stop within a line
    assert open_judging(judging.run).done == 1
    judging.add([right(ids(judging)[1])])
    assert file.read_bytes().startswith(whole) and open_judging(judging.run).done == 2
    for broken in (b"{\n", b'{"labels": 3}\n', whole.replace(first.encode(), b"zzzzzz")):
        file.write_bytes(broken + whole)
        with pytest.raises(InputError, match=r"labels\.jsonl, line 1, can't be read"):
            open_judging(judging.run)
    file.unlink()
    (judging.run.folder / "batches.json").write_text("{", encoding="utf-8")
    with pytest.raises(InputError, match=r"batches\.json can't be read"):
        open_judging(judging.run)


def test_a_batch_or_an_answer_that_there_isnt(judging: Judging) -> None:
    for number in (0, len(judging.batches) + 1):
        with pytest.raises(InputError, match=f"there is no batch {number}, only 2 of them"):
            judging.show(number)
    with pytest.raises(InputError, match="there is no answer 'zzzzzz'"):
        judging.show_item("zzzzzz")


def test_the_rules_name_all_that_a_label_has() -> None:
    names = (
        "`does`",
        "`right`",
        "`not_there`",
        "`wrong`",
        "`words`",
        "`additions`",
        "`serious`",
        "`expected`",
        "`given`",
    )
    assert all(name in RULES for name in names)
    assert "twice" not in RULES and "repeat" not in RULES
