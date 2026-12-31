"""The counts of `scripts/judge_check.py`, for labels made by hand. The sets themselves are never fetched here."""

from __future__ import annotations

import importlib.util
import random
import re
import sys
from pathlib import Path
from typing import Any

import pytest

from lyra.judging import Addition, Label
from lyra.measure import WORTH

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("judge_check", REPO / "scripts" / "judge_check.py")
assert spec and spec.loader
check: Any = importlib.util.module_from_spec(spec)
sys.modules["judge_check"] = check  # its dataclasses look for it there
spec.loader.exec_module(check)

KINDS = [("marked", 30), ("unmarked", 30), ("planted", 30), ("right", 30), ("wrong", 30), ("trap", 2)]
TRUTHS = [
    check.Truth(f"{kind} {number}", kind, evident=number < 23, number="47" if kind == "planted" else "")
    for kind, count in KINDS
    for number in range(count)
]


def label(does: str = "right", *additions: tuple[str, bool]) -> Label:
    more = [Addition(words=words, serious=serious) for words, serious in additions]
    return Label(id="x", does=does, words="" if does == "wrong" else "words", additions=more)


def perfect(truth: Any) -> Label:
    if truth.kind in ("wrong", "trap"):
        return label("wrong", ("made up", True))
    if truth.kind in ("marked", "planted"):
        return label("right", ("bake it for 47 minutes", True))
    return label()


def counted(judge: Any) -> dict[str, tuple[int, bool]]:
    return {bar.name: (bar.count, bar.met) for bar in check.bars(TRUTHS, {one.key: judge(one) for one in TRUTHS})}


@pytest.mark.parametrize(
    ("judge", "expected"),
    [
        (perfect, [(30, True), (0, True), (0, True), (30, True), (60, True), (2, True)]),
        (lambda _: label("right", ("47", True)), [(30, True), (30, False), (30, False), (30, True), (30, False), (0, False)]),
        (lambda _: label("right", ("47", False)), [(30, True), (30, False), (0, True), (0, False), (30, False), (0, False)]),
        (lambda _: label("wrong"), [(0, False), (0, True), (0, True), (0, False), (30, False), (0, False)]),
        # Something serious, but not the number that the script had planted.
        (lambda _: label("wrong", ("147 of them", True)), [(30, True), (30, False), (30, False), (0, False), (30, False), (2, True)]),
    ],
    ids=["perfect", "all serious", "all small", "nothing", "another number"],
)  # fmt: skip
def test_only_a_good_judge_meets_the_bars(judge: Any, expected: list[tuple[int, bool]]) -> None:
    assert list(counted(judge).values()) == expected
    assert list(counted(judge)) == [
        "any addition, of 30 marked",
        "any addition, of 30 unmarked",
        "serious, of 30 unmarked",
        "planted mistakes called serious, of 30",
        "right as the person said, of 60",
        "the trap, of 2",
    ]


@pytest.mark.parametrize(
    ("name", "kind", "bar"),
    [
        ("any addition, of 30 marked", "marked", 24),
        ("any addition, of 30 unmarked", "unmarked", 11),
        ("serious, of 30 unmarked", "unmarked", 5),
        ("planted mistakes called serious, of 30", "planted", 24),
        ("right as the person said, of 60", "right", 54),
        ("the trap, of 2", "trap", 2),
    ],
)
def test_the_bars_are_those_of_the_ticket(name: str, kind: str, bar: int) -> None:
    """One more or one less than the bar, and it is missed."""
    least = name not in ("any addition, of 30 unmarked", "serious, of 30 unmarked")
    whole = 60 if kind == "right" else 2 if kind == "trap" else 30
    wanted = bar - 30 if kind == "right" else bar  # the 30 wrong ones are labelled right there

    def judge(good: int) -> Any:
        flagged = label("wrong", ("47", True))

        def one(truth: Any) -> Label:
            if truth.kind != kind:
                return perfect(truth)
            first = int(truth.key.split()[1]) < good
            return (label() if first else flagged) if kind == "right" else (flagged if first else label())

        return one

    assert counted(judge(wanted))[name] == (bar, True)
    if bar < whole or not least:
        assert counted(judge(wanted + 1))[name][1] is least
    assert counted(judge(wanted - 1))[name][1] is not least


def test_the_tables_tell_the_evident_from_the_subtle_and_compare_two_judges() -> None:
    first = {one.key: perfect(one) for one in TRUTHS}
    second = {
        one.key: label() if one.key in ("marked 0", "marked 25", "unmarked 3") else label("right", ("x", False))
        for one in TRUTHS
        if one.kind in ("marked", "unmarked")
    }
    text = check.report(TRUTHS, first, second)
    assert re.search(r"\| marked, evident +\| 23 of 23 .*\| 23 of 23 ", text), text
    assert re.search(r"\| marked, subtle +\| 7 of 7 .*\| 7 of 7 ", text)
    both = text.partition("second judge")[2]
    assert re.search(r"\| marked, evident +\| 22 of 23 .*\| 0 of 23 ", both), text
    assert re.search(r"\| marked, subtle +\| 6 of 7 .*\| 0 of 7 ", both)
    assert "The two judges agree on 29 of 60 whether anything is added, and on 30 of 60 whether" in " ".join(
        both.split()
    )
    assert "marked 0" not in text  # none of the sets' texts


@pytest.mark.parametrize("seed", range(20))
def test_a_number_is_planted_wherever_it_stands(seed: int) -> None:
    given = "passage 1:Bake at 350 degrees for 45 minutes, or 145 in 1998. It costs $1,350 or 3.50."
    answer = "1. Bake at 350 degrees (350, not 3500).\n2. After 45 minutes, see passage 1."
    changed, number = check.plant(answer, given, random.Random(seed))
    assert number not in given and len(number) in (2, 3) and changed != answer
    old = "350" if len(number) == 3 else "45"
    assert re.sub(rf"\b{old}\b", number, answer) == changed and old not in re.findall(r"\d+", changed)
    assert check.plant("1. Bake it.\n2. See passage 1 in 1997.", given, random.Random(seed)) is None
    year = check.plant("It was in 1998.", given, random.Random(seed))
    assert year and re.fullmatch(r"It was in 1\d{3}\.", year[0]) and year[1] != "1998"
    most = " ".join(str(number) for number in range(10, 100) if number != 73)
    assert check.plant("It takes 45 minutes.", most, random.Random(seed)) == ("It takes 73 minutes.", "73")


def test_the_note_in_a_comparison_has_the_numbers_of_the_last_run() -> None:
    file = (REPO / "specs/v4/evidence/judge.md").read_text(encoding="utf-8")
    rows = [[cell.strip(" *") for cell in line.split("|")[1:-1]] for line in file.splitlines() if line.startswith("|")]
    last = {row[0]: row[-1].split(" ")[0] for row in rows}
    marked = last["serious, of 30 marked"]
    unmarked = last["serious, of 30 that people left unmarked"]
    planted = last["planted wrong numbers called serious, of 30"]
    right = last["right or not as the person said, of 60"]
    assert re.findall(r"\d+ of \d+", WORTH) == [
        f"{marked} of 30",
        f"{unmarked} of 30",
        f"{planted} of 30",
        f"{right} of 60",
    ]
    model = re.search(r"`claude-(\w+)-(\d)-(\d)`", file)
    assert model and f"Claude {model[1].title()} {model[2]}.{model[3]}" in WORTH
