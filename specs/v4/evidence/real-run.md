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
