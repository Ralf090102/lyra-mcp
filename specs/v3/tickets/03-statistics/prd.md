# 03 Statistics

`src/lyra/stats.py`: pure functions on numbers, standard library only. Nothing in it knows what a question or a RAG is.

## Interface
```python
def paired_p(differences: Sequence[float]) -> float            # two-sided, for "these come from no difference"
def holm(ps: Sequence[float], tests: int) -> list[float]       # corrected p-values, in the order given
def interval(successes: int, of: int) -> tuple[float, float]   # Wilson, 95%
def wins_needed(comparisons: int) -> int                       # the fewest one-sided changes that reach 0.05
```

## Rules
1. **`paired_p`** is the sign-flip permutation test on the mean. Zeros carry no information and are left out; without any other value the result is 1.
   - If all values that are left have the same size, it is the exact binomial sign test, for any number of them. That is the case for found and silent, where a difference is −1, 0 or 1.
   - Otherwise it is exact up to 16 values, by going through every flip. Above that it takes 20,000 random flips with a fixed seed and counts the observed one as one of them, so the result is never 0 and the same input always gives the same p.
   - Sums are compared with a tolerance relative to the sum of sizes, so that rounding doesn't decide a tie.
2. **`holm`** takes the number of tests, which may be more than the p-values given; the missing ones count as 1. It never returns more than 1, and a smaller p never becomes larger than a bigger one.
3. **`interval`** of 0 out of 0 is (0, 1).
4. **`wins_needed(m)`** is the smallest n with 2 · 0.5ⁿ ≤ 0.05 / m: 6 for one comparison, 7 for three.
5. A NaN or an infinity is a `ValueError`: the caller decides what to do about a missing score.

**May touch:** `src/lyra/stats.py`, `tests/unit/test_stats.py`, `tests/unit/test_stats_scipy.py`, `pyproject.toml`, `uv.lock` (SciPy in the `frameworks` group), `specs/v3/evidence/power.md`

**Must not touch:** everything else under `src/`
