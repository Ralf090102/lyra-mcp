# How many questions it takes

The chance that a real difference in `found` gets the verdict `better`, with one variant and p ≤ 0.05. Computed exactly from the sign test on 2026-12-26.

| Questions with an answer | A large difference: the setting wins 20% of the questions and loses 5% | A small one: wins 10%, loses 5% |
|---|---|---|
| 24 | 15% | 1% |
| 50 | 48% | 7% |
| 80 | 74% | 13% |
| 120 | 90% | 22% |

A setting that only wins needs six changed questions, whatever the size of the set; with three variants in one call, seven; with five, eight.

## Repeated with the finished code

5,000 simulated comparisons for each cell (`tests/unit/test_stats.py`, 2026-12-27):

| Questions with an answer | wins 20%, loses 5% | wins 10%, loses 5% |
|---|---|---|
| 24 | 15.0% | 1.1% |
| 50 | 48.2% | 6.3% |
| 80 | 74.1% | 13.6% |
| 120 | 90.3% | 23.1% |

A setting that changes a quarter of 80 questions, for the better as often as for the worse, is called better or worse in 2.9% of 2,000 comparisons, and one of three such settings in 2.1%.
