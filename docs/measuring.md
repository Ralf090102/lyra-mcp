# Measuring a RAG

`lyra compare` asks a set of questions under your RAG as it is and under each change, and says which change is better. This page is for somebody who has a wrapped RAG, so that `lyra check` passes, and no questions yet. The examples are the toy project of the README with [its eight questions](toy-questions.toml).

## 1. Write questions

They go into `~/.lyra/questions/<project>.toml`, below a first line `schema = 1`:

```toml
[[questions]]
query = "When does a puppy know what it is called?"
expect = ["learns its name within days"]
```

`expect` holds quotes from the passage that answers the question. A document with one of them in it is a right one. `reference`, the right answer as text, is only needed for an evaluate stage that takes one.

**Start from the source files.** Open some at random, pick a passage, and write a question that it answers. Add real questions that went wrong. Don't start from what the RAG returned: a set made of what it finds can't show what it misses.

**At most one question per passage.** Two questions about one passage are won or lost together. They count as two wins and are one.

**Ask as a user would**, not in the passage's words. "When does a puppy know what it is called?" tests more than "When does a dog learn its name?".

**Choose the quote with care.** Only letters and digits are compared, so capitals, broken lines, hyphens and Markdown don't matter. These do:

- It has to be long enough to be in one passage only. Six to ten words usually are. Under 8 letters and digits Lyra refuses it.
- It mustn't begin or end with a number: `18 days of leave` is also in `118 days of leave`.
- Nothing may stand inside it that the source has and the index doesn't, or the other way round: a page number, the mark of a footnote.
- If two passages answer the question, give a quote from each.

**Add questions that nothing in the data answers**, with `expect = []`. The RAG should return nothing for them. Without them, a setting that returns more always looks better. One for every four others is a good start, and 20 are better than 5. Ask about things that are nearly in the data: "How long do dogs live?" is a harder test for a RAG about pets than "What is the capital of France?".

## 2. How many

More than you would think. This is the chance that a real difference in `found` is called `better`, with one change in the call:

| Questions with an answer | A large difference: the setting wins 20% of the questions and loses 5% | A small one: wins 10%, loses 5% |
|---|---|---|
| 24 | 15% | 1% |
| 50 | 48% | 7% |
| 80 | 74% | 13% |
| 120 | 90% | 22% |

A change that only wins needs six questions that changed, however many there are, and with three changes in one call seven. Twenty questions already show where a RAG loses its documents. To prove a gain, plan for 80.

## 3. See what it misses

```
lyra compare toy
```

```
toy, pipeline query: 5 questions with an answer, 3 without

          found            after retrieve  silent  rank  characters  seconds
baseline  5 of 5  57-100%               5  0 of 3  0.80         400  0.00089

missed by baseline
  What does a cat cost per month?   not silent
  Do owls sleep during the day?   not silent
  How long do dogs live?   not silent
```

- **found**: for so many questions, a right document came out of the last step. The range is where the share would lie with more questions like these, with 95% certainty.
- **after retrieve**: the same after an earlier step. If retrieve finds 71 and rerank keeps 62, look at the reranker's cutoff first, not at the embeddings.
- **silent**: for so many of the questions without an answer, nothing came out, which is right.
- **rank**: 1 if the right document is always the first, 0.5 if it is always the second, 0 for a question without one.
- **characters**: what an answer has to read per question.

Read the missed questions before you change anything. For `retrieve never found it`, open the source: the quote may be wrong, or the document may never have been indexed.

## 4. Compare a change

Name it under `[variants.<name>]` in the manifest and pass `--with <name>`, as [the README](../README.md#is-it-better) shows. Every variant that you consider belongs in one call, since Lyra corrects the verdicts for their number.

- **`better` and `worse`** mean that chance alone would give such a difference in at most one of 20 comparisons.
- **`can't tell`** means that these questions don't settle it. It doesn't mean that both are equally good. The note says how many changed questions it takes.
- **Found and silent pull in opposite directions.** A stricter cutoff wins silence and loses finds. What a wrong passage costs is for you to say, so Lyra never adds the two up.

What a verdict doesn't cover:

- **Several measures.** Each has its own chance of a false `better`, so decide before the run which one counts.
- **Several calls.** Whoever tries settings again and again finds a `better` by chance in the end.
- **The size of the gain.** The best of many variants looks better than it is. Confirm it on questions that weren't used to choose it.

## 5. Compare with an earlier version

After a change to the code or the index there is no variant to name. Save a result before it:

```
lyra compare toy --save main
```

Make the change, then compare with that result. Here another chunking cut the passage about dogs in two:

```
lyra compare toy --against main
```

```
toy, pipeline query: 5 questions with an answer, 3 without
before: the saved result main

        found            after retrieve  silent  rank  characters  seconds
before  5 of 5  57-100%               5  0 of 3  0.80         400  0.00087
now     4 of 5  38-96%                4  0 of 3  0.60         388  0.00082

now against before
  found   can't tell  0 won, 1 lost  p = 1
  silent  can't tell  0 won, 0 lost  p = 1
  rank    can't tell                 p = 1

  lost  When does a puppy know what it is called?   retrieve never found it

missed by now
  When does a puppy know what it is called?   retrieve never found it
  What does a cat cost per month?   not silent
  Do owls sleep during the day?   not silent
  How long do dogs live?   not silent

Notes
  found: 1 question changed, and was lost; it takes 6 for a verdict
  1 question that `before` found has no right document after any step now. After another chunking the quote may be cut in two: then the passage is still there, and the quote has to be shorter. "When does a puppy know what it is called?"
```

If a quote was cut in two, shorten it and save the result again on the old version: a question whose quote has changed is a new one.

## 6. In CI

`--against` ends with an exit code:

| Exit code | Meaning |
|---|---|
| 0 | No question was lost, or no more than `--allow-lost` says. |
| 1 | More were lost on found and silent together, or a question ended in an error. For a pipeline with scores only: a score is `worse`. |
| 2 | It couldn't run: a mistake in the manifest, the questions or the command. |

One lost question is enough, whatever the verdict. For a RAG that always gives the same result, a lost question is a fact about that question. The machine needs `projects/`, `questions/` and `results/` from `~/.lyra`. `--save main --replace` keeps the new state once you accept it.

**A RAG that gives another result each time**, because it asks a language model or a translation service, loses and wins questions without any change. Measure that first: save a result, compare with it at once, and set `--allow-lost` to what was lost.
