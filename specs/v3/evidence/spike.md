# Spike, 2026-12-26

Orion as it is on the owner's machine: 232 passages, retrieval then a cross-encoder reranker. 24 questions, each written for a passage drawn at random, and each with a quote from it. "Found" means that a right passage is among the first five of the last step. Run through v2's engine from a script of 60 lines.

| Setting | Found | After retrieve | Came back empty | Documents per question | Against the first row |
|---|---|---|---|---|---|
| as in the manifest | 19/24 | 21 | 5 | 1.1 | |
| without the diversity step (MMR) | 20/24 | 23 | 4 | 1.2 | +1 −0, p = 1 |
| 20 candidates | 19/24 | 21 | 5 | 1.1 | +0 −0 |
| 20 candidates, no MMR | 20/24 | 23 | 4 | 1.3 | +1 −0, p = 1 |
| 20 candidates, no MMR, no rerank cutoff | 22/24 | 23 | 0 | 5.0 | +3 −0, p = 0.25 |
| a wrong distance setting worked around | 18/24 | 20 | 5 | 1.0 | +0 −1, p = 1 |
| the same, 20 candidates, no MMR, no cutoff | 22/24 | 24 | 0 | 5.0 | +3 −0, p = 0.25 |

All ten settings tried took 110 s, of which 40 s went into loading models twice.

**With 12 questions that the documents can't answer**, for the reranker's cutoff:

| Cutoff | Found | Silent when it should be |
|---|---|---|
| none | 22/24 | 0/12 |
| −8 | 22/24 | 9/12 |
| −3 | 22/24 | 12/12 |
| 0 (Orion's) | 20/24 | 12/12 |
| 2 | 19/24 | 12/12 |

## What it settles
- **Loss by step is the useful number.** Retrieval had found 23 of 24; the reranker's cutoff dropped three of them.
- **Reading code isn't measuring.** The distance setting is wrong in Orion's index, and working around it still gained nothing here.
- **24 questions are too few.** A setting that only wins needs six changed questions for p ≤ 0.05.
- **Questions without an answer are needed.** Without them, "no cutoff" looks best.
- **Some settings can't be reached with `args`.** The cutoff is an environment variable of Orion's, and Orion refuses a value below 0. So variants need `env`, and other steps for the cases that need a hook.
- **The same call twice gives the same result**, ids and scores, for all 24 questions. Retrieval needs no repeats.
- **Quotes need forgiving comparison.** Orion's index has "in formation", "of ten" and "k 1".
