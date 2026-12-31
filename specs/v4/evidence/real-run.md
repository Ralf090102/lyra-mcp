# Real run on Orion, 2026-12-31

Does a looser cutoff, or a stricter prompt, make Orion's answers better? Run with the installed wheel, on a copy of Orion's data. No question, quote, passage, answer or path is in here: the repo is public.

## Decided before the first answer

Committed before Orion was asked for any of these answers.

- **Questions:** the 108 of v3, 84 with an answer and 24 without (SHA-256 `35d670591c7e1daa01f8424004c0709418caa80cb8c19cd33bb23bb805001df2`). They aren't new. v3 chose the cutoff -3 on them, and the experiment looked at the passages of every cutoff below, and at 138 answers to 23 of them, all from passages of cutoff -8.
- **The first row** is Orion's chat page as it is: 20 candidates, up to five passages, cutoff -3, prompt `chat`, `mistral:latest` at its own temperature.
- **Three changes in one call**, each by itself, as in `examples/orion/orion.toml`:
  - `minus_5`: cutoff -5,
  - `minus_8`: cutoff -8,
  - `says_so`: one paragraph more in the prompt. Every fact has to come from the documents, and if they don't hold what was asked, the answer says so and stops.
- **One answer per question.** The result is saved as `chat-page`.
- **What counts:** `right` for the two cutoffs, since they are there to find more, and `made up` for `says_so`. The other of the two is reported beside it. A change is worth making if what counts is `better` and the other isn't `worse`.
- **What I expect:**
  - `minus_5`: `can't tell` on both. The right passage comes through for five questions more, and seven that change the same way are the least for a verdict with three changes.
  - `minus_8`: right goes up. The passage comes through for eleven more, so `better` is possible and not sure. Made up: no verdict. Without passages this prompt answers from what the model knows, which is made up as well.
  - `says_so`: made up goes down, `better`. Right: `can't tell`, a little lower if the model says too often that nothing is there.
- **The gate**, on 40 of the questions, drawn with seed 13 (30 with an answer, 10 without): with nothing changed, some questions change by chance, and right and made up are `can't tell`. With each passage cut to its first 80 characters, right is `worse`.

## 1. The comparison, stopped once

With the wheel of commit `c89392f`, installed in an environment of its own, and a settled copy of Orion's data as in ticket 11:

```
lyra compare orion answer --with minus_5 --with minus_8 --with says_so --save chat-page
```

- The commit with the settings (`3adad9b`) is older than the first answer.
- **Killed with its whole process tree** after 953 s, at 200 of 432 answers. The same command said `went on with the run …: 200 of 432 answers were there`, asked the other 232 in 1,252 s, and saved the result. Exit code 0.
- **Asking took 36 min 45 s in all**, and 40 were allowed. Of the 432 answers, 36 were taken over from an earlier row, since the model would have got exactly the same. None failed.
- The run was meant to start hours earlier. An earlier start was stopped by the user before the first answer. After a restart of the PC, the model ran at 2 tokens a second instead of 46: Ollama's Vulkan part had put 1 GB of it or more into the PC's own memory. With `GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM=1` for the Ollama of this run it was 50. The setting says where the model lies, and nothing of how it answers.

## 2. The judges

Seven new sessions of Claude Opus 5.6 at the same time, each with six or seven of the 43 batches and with nothing but `next_answers` and `judge_answers`. They labelled 436 answers, 40 of them for the second time, in 1 min 57 s. No label was refused, and none is missing.

## 3. The verdicts

```
          found             after retrieve    silent  rank  characters
baseline  67 of 84  70-87%              82  18 of 24  0.72         885
minus_5   72 of 84  77-92%              82  14 of 24  0.76        1175
minus_8   78 of 84  85-97%              82  11 of 24  0.82        1634
says_so   67 of 84  70-87%              82  18 of 24  0.72         885

          right             made up            small  not there  seconds
baseline  66 of 84  69-86%  56 of 108  43-61%     23   18 of 24      3.4
minus_5   68 of 84  71-88%  51 of 108  38-57%     23   17 of 24      4.4
minus_8   74 of 84  79-93%  44 of 108  32-50%     20   17 of 24        5
says_so   65 of 84  67-85%  36 of 108  25-43%     28   21 of 24      3.1

minus_5   right    can't tell  3 won, 1 lost   p = 1
          made up  can't tell  12 won, 7 lost  p = 0.359
minus_8   right    can't tell  11 won, 3 lost  p = 0.172
          made up  can't tell  20 won, 8 lost  p = 0.071
          found    better      11 won, 0 lost  p = 0.003
          silent   worse       0 won, 7 lost   p = 0.047
says_so   right    can't tell  2 won, 3 lost   p = 1
          made up  better      23 won, 3 lost  p < 0.001
```

The verdicts are cut out of the longer lists, which name questions.

- **`says_so` is worth making**, by the rule from before the run: what counts for it is `better`, and the other isn't `worse`.
- **Neither cutoff is.** `minus_8` was right for eight questions more and made up less, and neither is proven.
- **What was expected:** `minus_5` and `says_so` came out as expected. `minus_8` was expected to be right more often, with or without a verdict, and has none. No verdict was expected on made up either. That it leans towards less wasn't expected.
- **Still 36 of 108** answers with something serious made up under the stricter prompt, 15 of them to the 24 questions without an answer.
- **The judge** gave the same label twice for 36 of 40.
- **Counted again** by a script that has nothing of Lyra's and reads only the kept files: every number of right and made up, every count of won and lost, and every p-value is the same.

## 4. A new session

In another home with 40 of the questions, a new Claude session with Lyra's tools got "Would a looser cutoff make Orion's answers better?" and nothing else.

- It looked at the three stages, compared both cutoffs in one call, and gave the 13 batches to four new agents. It told them not to look for the setting that an answer comes from.
- **Its reply:** the questions don't show that a looser cutoff makes the answers better, or worse, and the cutoff should stay at -3 for now. It named the 8 won and 1 lost on made up for `minus_8` (p = 0.078) and said that this isn't proven. It gave the judge's numbers from the check, and advised to read the answers that decided. As the next step it proposed more questions, and a look at the prompt, since 19 of 40 answers had something serious made up.
- **It claims no more than the verdict,** which is `can't tell` on every measure:

```
          right             made up           small  not there
baseline  26 of 30  70-95%  19 of 40  33-63%      5    8 of 10
minus_5   27 of 30  74-97%  20 of 40  35-65%      6    7 of 10
minus_8   28 of 30  79-98%  12 of 40  18-45%     12    7 of 10
```

18 min 18 s in all, 120 answers and the judging included.

## 5. The gate

The same 40 questions, one row, saved as `before`. Then two comparisons with it. The old answers were judged again among the new ones each time, by two new sessions.

| What was done | `compare`, before the judging | right | made up | `lyra answers` | with `--allow-lost 3` |
|---|---|---|---|---|---|
| Nothing changed | exit 0, and a warning that not all answers are judged | 25 and 25 of 30, 0 won, 0 lost, `can't tell` | 18 and 18 of 40, 3 won, 3 lost, `can't tell` | exit 0 | exit 0 |
| Each passage cut to its first 80 characters | the same | 26 and 14 of 30, 0 won, 12 lost, `worse` (p < 0.001) | 18 and 32 of 40, 0 won, 14 lost, `worse` (p < 0.001) | exit 1 | exit 1 |

- **By chance alone**, with new answers from the same setup, six of 40 questions changed on made up and none on right.
- **`compare` can't fail on right or made up before somebody has judged.** It says so, and `lyra answers` has the exit code afterwards.
- **What doesn't look at the answers didn't notice the cut:** found, silent and rank are the same in both.
- **The judge on the same 40 old answers, twice, in different company:** the same label for right 39 times, and for made up 40 times. Within the second comparison it agreed with itself on 6 of 8 answers, and the note `careful: … the verdicts on the answers may not hold` stood below the table. With 12 and 14 lost and none won it doesn't change the outcome.

## 6. How long, and how much

| | Time | New text read by the judges | Written by them |
|---|---|---|---|
| 108 questions, 4 rows | asking 36 min 45 s, judging 1 min 57 s | 566,000 tokens | 83,000 tokens |
| 40 questions, 3 rows, in the new session | 18 min 18 s for all of it | not counted | not counted |
| 40 questions, saved | 5 min 35 s | none | none |
| 40 questions, nothing changed | asking 4 min 15 s, judging 1 min 27 s | 77,000 tokens | 20,000 tokens |
| 40 questions, passages cut | asking 4 min 48 s, judging 1 min 46 s | 73,000 tokens | 25,000 tokens |

A session reads what it already has again with each call, which is cheaper and isn't in the table: 1,952,000 tokens for the 43 batches.

## 7. The bug sweep

Eight findings over the whole version, five of them important, all fixed in `c89392f`. Six were in the code. Each of those fixes has a test that failed before, and 15 of 15 deliberate breaks of them were noticed. One was a test that counted on fixed waiting times, and one a wrong sentence in `docs/design.md`.

## 8. What Orion's plan can use

- **Take the stricter prompt.** Something serious was made up in 36 of 108 answers instead of 56, and the answers were right as often as before (65 and 66 of 84).
- **Leave the cutoff at -3 for now.** With -8 the right passage came through for 11 questions more, and 74 answers were right where 66 were. By the rule from before the run that isn't proven.
- **The next comparison** would be the stricter prompt with cutoff -8 against the stricter prompt alone, on more questions. Nobody has measured the two together.
- **A third of the answers** still has something serious made up under the stricter prompt.

## 9. What was left alone

- Orion's repo and data and the user's `~/.lyra`: the same 77 files by hash as before the run.
- Ollama wasn't running before, and is closed again. No process of the run is left.
- A script looked in this file for the questions, quotes, answers, passages and judges' words of all runs, five words at a time, and for paths and addresses. It finds nothing, and it finds a question, an answer and a path that are put in on purpose.
