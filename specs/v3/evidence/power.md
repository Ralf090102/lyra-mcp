# How many questions it takes

The chance that a real difference in `found` gets the verdict `better`, with one variant and p ≤ 0.05. Computed exactly from the sign test on 2026-12-26; ticket 03 repeats it with the finished code.

| Questions with an answer | A large difference: the setting wins 20% of the questions and loses 5% | A small one: wins 10%, loses 5% |
|---|---|---|
| 24 | 15% | 1% |
| 50 | 48% | 7% |
| 80 | 74% | 13% |
| 120 | 90% | 22% |

A setting that only wins needs six changed questions, whatever the size of the set; with three variants in one call, seven; with five, eight.
