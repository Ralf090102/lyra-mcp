"""Whether a difference between two settings is more than chance. Numbers only: what they measure is the caller's."""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from statistics import NormalDist

SIGNIFICANT = 0.05
EXACT_UP_TO = 16  # values; there are 65,536 ways to choose their signs
DRAWS = 20_000
ROUNDING = 1e-9  # relative
Z = NormalDist().inv_cdf(0.975)  # for an interval of 95%


def paired_p(differences: Sequence[float]) -> float:
    """How likely differences this uneven are if the setting changes nothing, so that each could as well have had the
    other sign. Two-sided."""
    _refuse_what_is_no_number(differences)
    largest = max(map(abs, differences), default=0)
    values = [difference / largest for difference in differences if difference]
    if not values:
        return 1.0
    if min(map(abs, values)) >= 1 - ROUNDING:  # then only the signs matter
        return _sign_test(sum(value > 0 for value in values), len(values))
    observed = abs(sum(values)) - ROUNDING * sum(map(abs, values))
    if len(values) <= EXACT_UP_TO:
        sums = _all_sums(values)
        return sum(abs(one) >= observed for one in sums) / len(sums)
    # Eight signs are drawn with one byte, which picks one of the 256 sums that eight values can have.
    chance = random.Random(0)
    tables = [_all_sums(values[start : start + 8]) for start in range(0, len(values), 8)]
    extreme = 0
    for _ in range(DRAWS):
        drawn = zip(tables, chance.randbytes(len(tables)), strict=True)
        extreme += abs(sum(table[byte % len(table)] for table, byte in drawn)) >= observed
    return (extreme + 1) / (DRAWS + 1)  # the observed one is a draw too


def _refuse_what_is_no_number(values: Sequence[float]) -> None:
    if not all(map(math.isfinite, values)):
        raise ValueError("a value is missing or infinite")


def _sign_test(wins: int, changed: int) -> float:
    fewer = min(wins, changed - wins)
    return min(1.0, 2 * sum(math.comb(changed, n) for n in range(fewer + 1)) / 2**changed)


def _all_sums(values: Sequence[float]) -> list[float]:
    """One sum for each way to choose the signs."""
    sums = [0.0]
    for value in values:
        sums = [one + value for one in sums] + [one - value for one in sums]
    return sums


def holm(ps: Sequence[float], tests: int) -> list[float]:
    """The p-values corrected for looking at so many at once, in the order given. Tests without a result count as 1."""
    _refuse_what_is_no_number(ps)
    if tests < len(ps):
        raise ValueError(f"{len(ps)} results of {tests} tests")
    corrected, highest = [0.0] * len(ps), 0.0
    for rank, index in enumerate(sorted(range(len(ps)), key=lambda index: ps[index])):
        highest = min(1.0, max(highest, (tests - rank) * ps[index]))
        corrected[index] = highest
    return corrected


def interval(successes: int, of: int) -> tuple[float, float]:
    """Between which shares the true one lies with 95% certainty (Wilson)."""
    if not 0 <= successes <= of:
        raise ValueError(f"{successes} of {of}")
    if not of:
        return 0.0, 1.0
    share, weight = successes / of, Z**2 / of
    middle = share + weight / 2
    spread = Z * math.sqrt(share * (1 - share) / of + weight / of / 4)
    # At either end the two terms are equal, and rounding must not leave a difference.
    low = (middle - spread) / (1 + weight) if successes else 0.0
    return low, (middle + spread) / (1 + weight) if successes < of else 1.0


def wins_needed(comparisons: int) -> int:
    """The fewest changed questions, all won, that reach the verdict `better` with so many variants in one call."""
    wins = 1
    while 2 * 0.5**wins > SIGNIFICANT / comparisons:
        wins += 1
    return wins
