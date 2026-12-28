# Real run on Orion, 2026-12-28

On the owner's machine (Windows), read-only towards Orion. No query, quote, document text, answer or path is in here: the repo is public.

## Decided before the first run

Committed before Orion was asked any of these questions.

- **Questions:** 84 with an answer and 24 without, in `~/.lyra/questions/orion.toml` (SHA-256 `35d670591c7e1daa01f8424004c0709418caa80cb8c19cd33bb23bb805001df2`).
  - The passages come from Orion's index, 232 of them. Its sources were copied from many places, and the index shows which passages there are. So what ingestion lost can't be seen in this run.
  - The 24 passages of the spike were left out. The other 208 were shuffled once with seed 10, and the first 84 got one question each. None was skipped.
  - The questions were written from the passages, before anything was retrieved. Three have a quote from a second passage that answers them too. No passage is right for two questions, and none is one of the spike's.
  - Of the 24 without an answer, 16 are near misses on the documents' own subjects and 8 are about something else. For each near miss, the index was read and searched for an answer.
- **The one comparison:** the variant `wider` against the baseline. 20 candidates instead of 5, no diversity step (MMR), and a cutoff of −3 instead of 0. Everything else is as in the manifest.
- **What counts:** the verdict on `found`. `silent` is reported beside it.
- **One difference from the spike:** its rerank step returned up to 5 passages. The owner's manifest says 3, and it stays 3 in both rows, since the ticket names three changes and this isn't one.

## 1. The questions
`lyra check orion`: 108 questions, 24 of them without an answer. Of the 84 passages, 59 are prose, and 25 are code, configuration or Markdown. The spike had prose only.

## 2. The comparison
`lyra 0.3.0`, installed from the built wheel with `uv tool install`.

```
lyra compare orion query --with wider --json
```

161 s, with the models loaded from nothing. Exit 0.

| | Found | After retrieve | Silent | Rank | Characters | Seconds |
|---|---|---|---|---|---|---|
| baseline | 40 of 84 (37–58%) | 47 | 20 of 24 | 0.46 | 246 | 0.31 |
| `wider` | 58 of 84 (59–78%) | 71 | 19 of 24 | 0.64 | 555 | 0.32 |

| `wider` against baseline | Won | Lost | p | Verdict |
|---|---|---|---|---|
| found | 18 | 0 | 0.0000076 | **better** |
| silent | 0 | 1 | 1 | can't tell |
| rank | 18 | 1 | 0.00005 | better |

- The spike's setting is confirmed on questions that it wasn't chosen on.
- The gain is there for both kinds of passages: 36 to 48 of 59 for prose, 4 to 10 of 25 for the others.
- The baseline finds fewer than in the spike (48%, there 79%). The questions about code are harder, and the last step returns 3 passages and not 5.
- For 13 questions no step of either row had the right passage.

## 3. Looking around
Exploration, in a copy of the Lyra home. One call with ten variants, so the p-values are corrected for ten. 435 s. The verdicts are on `found`, and `silent` has one of its own where it changed enough.

| Setting | Found | After retrieve | Silent | Won, lost | Verdict on found |
|---|---|---|---|---|---|
| baseline | 40 | 47 | 20 | | |
| no diversity step | 45 | 65 | 20 | 5, 0 | can't tell |
| 20 candidates | 42 | 51 | 20 | 2, 0 | can't tell |
| 20, no diversity step | 47 | 71 | 19 | 7, 0 | can't tell |
| the same, cutoff −8 | 66 | 71 | 13 | 26, 0 | better |
| the same, no cutoff | 67 | 71 | 0 | 27, 0 | better, and silent is **worse** |
| the same, cutoff 2 | 35 | 71 | 22 | 3, 8 | can't tell |
| only the cutoff −3 | 46 | 47 | 20 | 6, 0 | can't tell |
| the distance setting worked around | 41 | 48 | 20 | 3, 2 | can't tell |
| the same, 20, no diversity step | 47 | 81 | 18 | 7, 0 | can't tell |
| the same, no cutoff | 72 | 81 | 0 | 32, 0 | better, and silent is **worse** |

- More candidates alone or a lower cutoff alone doesn't get a verdict here. `wider`, which does both, does.
- The diversity step loses right passages: without it, 65 instead of 47 come out of retrieval.
- The best of eleven rows looks better than it is. None of these was confirmed on other questions.

## 4. The oracle
`scripts/oracle.py` in Orion's own Python, with the settings of both rows written down in it once more, on the file of step 2:

```
baseline: 40 of 84 found, 20 of 24 silent, rank 0.458333
wider: 58 of 84 found, 19 of 24 silent, rank 0.640873
the same
```

Exit 0. Each of the 108 questions has the same ranks after both steps and as many documents at the end. With `--k 2` for the direct call of the baseline: 34 found, 21 silent, the questions that differ, exit 1.

## 5. The gate
In a copy of the Lyra home:

| Command | Exit code | Result | Seconds |
|---|---|---|---|
| `lyra compare orion query --save main` | 0 | `Saved as main` | 45 |
| `lyra compare orion query --against main`, nothing changed | 0 | 0 won, 0 lost on each measure | 52 |
| the same with `k = 1` for retrieve in the copy's manifest | 1 | 30 of 84 found; 4 won, 14 lost, p = 0.031, `worse` | 26 |

## 6. A new Claude session
Claude Code 2.1.358, Opus 5.6, `claude -p` in an empty folder, with Lyra's server only and without the owner's hooks. It got "Would more candidates make Orion's retrieval better?" and nothing else. It read the owner's note on Orion by itself, which has the numbers of the spike.

- It called `list_projects`, `describe_stage` twice, and `compare` once with three variants of its own: 10, 20 and 40 candidates.
- The verdicts were `can't tell`: 1, 2 and 2 won, none lost.
- Its answer: "Not measurably, on the dev index", "too few to tell from chance", and that it takes 7 changed questions for a verdict. It then named the two steps where more passages are lost, marked the causes as likely, and offered to test the cutoff on questions it wasn't fitted on.
- 201 s. Nothing in the Lyra home was changed.

## 7. What stayed as it was
- The live tests of Orion: 6 passed. Five in one run. The sixth needs Ollama, which wasn't running, and passed once it was.
- `lyra check orion`: 4 ok, with the scores of v2 (0.7989, then 8.853).
- `git status` of Orion is the same before and after. In its index every passage and its metadata are the same. Chroma, which holds it, added a row to its own table of locks each time that Orion opened it, 19 in all.
- Orion keeps the embedding of each question in a cache of its own, outside git, as it does for any question. So that file grew.
- A live test searches all files of this repo for each query and quote of the set, and finds none. Each one that is put into this file on purpose is found.
- Free memory before the run: 7.8 GB. WiQAS wasn't run.
