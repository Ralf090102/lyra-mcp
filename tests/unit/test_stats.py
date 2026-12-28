"""When a difference between two settings counts as one. The comparison with SciPy is in test_stats_scipy.py."""

from __future__ import annotations

import math
import random
import time
from collections.abc import Iterator

import pytest

from lyra.stats import SIGNIFICANT, holm, interval, paired_p, wins_needed


def changes(chance: random.Random, questions: int, won: float, lost: float) -> list[int]:
    """What a setting does to so many questions: 1 for one it wins, -1 for one it loses."""
    draws = (chance.random() for _ in range(questions))
    return [1 if draw < won else -1 if draw < won + lost else 0 for draw in draws]


@pytest.fixture(autouse=True)
def quick() -> Iterator[None]:
    started = time.perf_counter()
    yield
    assert time.perf_counter() - started < 20


@pytest.mark.parametrize(
    ("differences", "p"),
    [
        ([], 1),
        ([0, 0, 0.0], 1),
        ([1, 1, 1], 0.25),
        ([0, 1, 0, 1, 1, 0], 0.25),  # what stays the same says nothing
        ([1] * 6, 0.03125),
        ([-0.5] * 6, 0.03125),
        ([1] * 5 + [-1], 0.21875),
        ([1, -1], 1),
        ([1] * 8, 2 / 2**8),
        ([1] * 40 + [-1] * 20, 0.01348929373119186),  # `scipy.stats.binomtest(40, 60)`
        ([1, 2, 3], 0.25),  # 2 of the 8 ways to choose the signs are as extreme
        ([3, -1, -2], 1),
        ([5, 1, -1, 2], 0.375),  # it adds up to 7. Of the 16 ways two give 7, one gives 9, and as many -7 and -9
    ],
)
def test_worked_by_hand(differences: list[float], p: float) -> None:
    assert paired_p(differences) == pytest.approx(p, abs=1e-12)


@pytest.mark.parametrize("count", [3, 16, 17, 60])
def test_rounding_does_not_decide_a_tie(count: int) -> None:
    """0.3 - 0.2 is less than 0.2 - 0.1 to a computer, and 1e300 times as much is still the same question."""
    uneven = [0.3 - 0.2, 0.2 - 0.1, 0.1] * count
    assert paired_p(uneven[:count]) == 2 / 2**count
    mixed = [0.1, 0.2, 0.3, -0.6, 0.7, -0.4] * 2
    assert paired_p(mixed) == paired_p([round(10 * one) for one in mixed]) == paired_p([1e308 * one for one in mixed])


def test_many_different_sizes_are_drawn_at_random_and_always_give_the_same() -> None:
    chance = random.Random(5)
    one_sided = [chance.random() + 0.1 for _ in range(40)]
    assert paired_p(one_sided) == 1 / 20_001  # never 0: the observed one is one of the draws
    mixed = [chance.gauss(0.2, 1) for _ in range(40)]
    assert 0 < paired_p(mixed) == paired_p(mixed) <= 1
    assert paired_p(mixed) == paired_p([-one for one in mixed]) and paired_p([*mixed, -sum(mixed)]) == 1


@pytest.mark.parametrize("wrong", [math.nan, math.inf, -math.inf])
def test_a_number_that_is_none_is_the_callers_to_handle(wrong: float) -> None:
    with pytest.raises(ValueError):
        paired_p([1, wrong])
    with pytest.raises(ValueError):
        holm([0.5, wrong], 2)


@pytest.mark.parametrize(
    ("ps", "tests", "corrected"),
    [
        ([], 0, []),
        ([0.03125], 1, [0.03125]),
        ([0.03125], 3, [0.09375]),  # two that failed count as well
        ([0.03125, 1, 1], 3, [0.09375, 1, 1]),
        ([0.03125, 0.0001, 0.0001], 3, [0.03125, 0.0003, 0.0003]),
        ([0.04, 0.01, 0.03], 3, [0.06, 0.03, 0.06]),  # 0.04 alone would become less than 0.03 does
        ([0.6, 0.7], 2, [1, 1]),
    ],
)
def test_several_variants_are_corrected_for(ps: list[float], tests: int, corrected: list[float]) -> None:
    assert holm(ps, tests) == pytest.approx(corrected)


def test_fewer_tests_than_results_is_a_mistake() -> None:
    with pytest.raises(ValueError):
        holm([0.5, 0.5], 1)


def test_intervals() -> None:
    assert interval(0, 0) == (0, 1)
    assert interval(62, 80) == pytest.approx((0.6721, 0.8527), abs=1e-4)  # 67 to 85% in the ticket for the table
    for of in range(1, 500):  # exactly, whatever a machine makes of the last digit
        assert interval(0, of)[0] == 0 and interval(of, of)[1] == 1
    for successes, of in ((-1, 5), (6, 5)):
        with pytest.raises(ValueError):
            interval(successes, of)


def test_how_many_wins_it_takes() -> None:
    assert [wins_needed(comparisons) for comparisons in (1, 2, 3, 5, 10)] == [6, 7, 7, 8, 9]
    for comparisons in range(1, 30):
        needed = wins_needed(comparisons)
        assert holm([paired_p([1] * needed)], comparisons)[0] <= SIGNIFICANT
        assert holm([paired_p([1] * (needed - 1))], comparisons)[0] > SIGNIFICANT


# --- what the verdicts are worth -----------------------------------------------------------------------------


@pytest.mark.parametrize("variants", [1, 3])
def test_a_setting_that_changes_nothing_is_rarely_called_different(variants: int) -> None:
    """It changes a quarter of 80 questions, for the better as often as for the worse."""
    chance, alarms = random.Random(11), 0
    for _ in range(2000):
        ps = [paired_p(changes(chance, 80, 0.125, 0.125)) for _ in range(variants)]
        alarms += any(p <= SIGNIFICANT for p in holm(ps, variants))
    assert 0 < alarms / 2000 <= 0.05


@pytest.mark.parametrize("won", [0.2, 0.1])
@pytest.mark.parametrize("questions", [24, 50, 80, 120])
def test_the_table_of_how_many_questions_it_takes(questions: int, won: float) -> None:
    """The table in `specs/v3/evidence/power.md`, which was computed without this code."""
    table = {24: (15, 1), 50: (48, 7), 80: (74, 13), 120: (90, 22)}
    chance = random.Random(questions)
    found = 0
    for _ in range(5000):
        differences = changes(chance, questions, won, 0.05)
        found += sum(differences) > 0 and paired_p(differences) <= SIGNIFICANT
    assert found / 50 == pytest.approx(table[questions][won == 0.1], abs=3)
