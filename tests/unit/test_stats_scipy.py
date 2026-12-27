"""Lyra's statistics against SciPy's, on generated input."""

from __future__ import annotations

import random

import pytest

from lyra.stats import interval, paired_p

pytestmark = [pytest.mark.frameworks, pytest.mark.timeout(240)]
np = pytest.importorskip("numpy")
stats = pytest.importorskip("scipy.stats")


def flipped(values: list[float], draws: float = np.inf) -> float:
    """SciPy's sign-flip test on the mean."""
    done = stats.permutation_test(
        (np.array(values),),
        lambda x, axis: np.mean(x, axis=axis),
        permutation_type="samples",
        n_resamples=draws,
        vectorized=True,
        rng=np.random.default_rng(3),
    )
    return float(done.pvalue)


def test_signs_and_intervals() -> None:
    chance = random.Random(1)
    for _ in range(300):
        won, lost = chance.randint(0, 60), chance.randint(0, 60)
        size = chance.choice([1, 0.5, 0.1])
        differences = [size] * won + [-size] * lost + [0] * chance.randint(0, 20)
        chance.shuffle(differences)
        both = won + lost
        assert paired_p(differences) == pytest.approx(stats.binomtest(won, both).pvalue if both else 1, abs=1e-9)
        if both:
            there = stats.binomtest(won, both).proportion_ci(confidence_level=0.95, method="wilson")
            assert interval(won, both) == pytest.approx((there.low, there.high), abs=1e-9)


def test_every_flip() -> None:
    chance = random.Random(2)
    for number in range(300):
        count = 16 if number < 5 else chance.randint(2, 11)  # SciPy takes no single value
        ties = number % 2  # in quarters, which add up without rounding
        values = [chance.randint(-8, 8) / 4 if ties else chance.gauss(0.3, 1) for _ in range(count)]
        assert paired_p(values) == pytest.approx(flipped(values), abs=1e-9), values


def test_flips_at_random() -> None:
    chance = random.Random(3)
    for count in (17, 18, 25, 40, 60, 80):
        for shift in (0.0, 0.3):
            values = [chance.gauss(shift, 1) for _ in range(count)]
            assert paired_p(values) == pytest.approx(flipped(values, 100_000), abs=0.02), values
