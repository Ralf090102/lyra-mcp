# Measuring a RAG

`lyra compare` asks a set of questions under your RAG as it is and under each change, and says which change is better: whether it finds the right passages, and with a judge, whether its answers are right and hold nothing made up. This page is for somebody who has a wrapped RAG, so that `lyra check` passes, and no questions yet. The examples are the toy project of the README with [its eight questions](toy-questions.toml).

## 1. Write questions

They go into `~/.lyra/questions/<project>.toml`, below a first line `schema = 1`. Make the folder if it isn't there.

```toml
[[questions]]
query = "When does a puppy know what it is called?"
expect = ["learns its name within days"]
```

`expect` holds quotes from the passage that answers the question. A document with one of them in it is a right one. `reference`, the right answer as text, is only needed for an evaluate stage that takes one. `facts` are for [answers without a judge](#facts-for-ci).

**Start from the documents that were indexed.** Open some at random, pick a passage, and write a question that it answers. Add real questions that went wrong. Don't start from what the RAG returned: a set made of what it finds can't show what it misses.

**At most one question per passage**, which here is the piece of text that the RAG returns as one document. Two questions about one passage are won or lost together. They count as two wins and are one. This rule goes before any number below: a RAG over ten passages gets ten questions, and those can show what it misses but hardly prove a gain.

**Ask as a user would**, not in the passage's words. "When does a puppy know what it is called?" tests more than "When does a dog learn its name?".

**Choose the quote with care.** Only letters and digits are compared, so capitals, broken lines, hyphens and Markdown don't matter. These do:

- It has to be long enough to be in one passage only. Five to ten words usually are. Under 8 letters and digits Lyra refuses it.
- It mustn't begin or end with a number: `18 days of leave` is also in `118 days of leave`.
- Nothing may stand inside it that the source has and the index doesn't, or the other way round: a page number, the mark of a footnote.
- If two passages answer the question, give a quote from each.

**Add questions that nothing in the data answers**, with `expect = []`. The RAG should return nothing for them. Without them, a looser cutoff always looks better. Write one for every four questions that have an answer, and at least 20 if a cutoff is what you want to choose. Ask about things that are nearly in the data: "How long do dogs live?" is a harder test for a RAG about pets than "What is the capital of France?".

## 2. How many

More than you would think. This is the chance that a real difference in `found` is called `better`, with one change in the call:

| Questions with an answer | A large difference: the setting wins 20% of the questions and loses 5% | A small one: wins 10%, loses 5% |
|---|---|---|
| 24 | 15% | 1% |
| 50 | 48% | 7% |
| 80 | 74% | 13% |
| 120 | 90% | 22% |

If all the questions that changed went the same way, a verdict takes six of them, and seven with three changes in one call. So fewer than six questions of a kind, with an answer or without, can't give a verdict on it. Twenty already show where a RAG loses its documents. To prove a gain, plan for 80.

**With only ten**, take eight with an answer and two without. That is enough to see a setting that spoils most answers. The two without an answer can't give a verdict on `silent`, so read what comes back for them. `made up` counts all ten.

## 3. See what it misses

```
lyra compare toy query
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
- **silent**: for so many of the questions without an answer, nothing at all came out, which is right. A cutoff changes that. The number of documents, such as `k`, can't.
- **rank**: where the right document came out of the last step: 1 if always first, 0.5 if always second, 0 where there is none.
- **characters**: how much text came out of the last step, on average over all questions. **seconds** is the median time of a question.

Read the missed questions before you change anything. They are listed as long as you compare no variant. `retrieve never found it` has three usual causes: the quote is wrong, the document was never indexed, or it came just after the last one that the retriever returned. A larger `k` in `run_stage` shows the last.

## 4. Compare a change

Name it under `[variants.<name>]` in the manifest and pass `--with <name>`, as [the README](../README.md#is-it-better) shows. Every variant that you consider belongs in one call, since Lyra corrects the verdicts for their number.

- **`better` and `worse`** mean that chance alone would give such a difference in at most one of 20 comparisons.
- **`can't tell`** means that these questions don't settle it. It doesn't mean that both are equally good. The note says how many changed questions it takes.
- **"Is the cheaper setting as good?"** No test can prove that two settings are equal. Read the lost questions, and decide whether you can live without them. If none of 80 changed, then with 95% certainty fewer than 4 in 100 would.
- **Found and silent pull in opposite directions.** A stricter cutoff wins silence and loses finds. What a wrong passage costs is for you to say, so Lyra never adds the two up.

What a verdict doesn't cover:

- **Several measures and several calls.** Each has its own chance of a false `better`, so decide before the run which measure counts.
- **What a score means.** Lyra reads higher as better. Name a score of which less is better, such as a rate of errors, under [`lower_is_better`](../README.md#stagesname) in its stage.
- **The size of the gain.** The best of many variants looks better than it is. Confirm it on questions that weren't used to choose it.

## 5. Compare with an earlier version

After a change to the code or the index there is no variant to name. Save a result before it:

```
lyra compare toy query --save main
```

Make the change, then compare with that result. Here another chunking cut the passage about dogs in two:

```
lyra compare toy query --against main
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
  found: 1 question changed, and was lost; it takes 6 for a verdict, and only 5 were compared
  1 question that `before` found has no right document after any step now. After another chunking the quote may be cut in two: then the passage is still there, and the quote has to be shorter. "When does a puppy know what it is called?"
```

If a quote was cut in two, shorten it and save the result again on the old version: a question whose quote has changed is a new one. After adding questions, save again too. A run with `--against` asks only those that the saved result has, so it can't be saved itself then.

**If the pipeline answers** and what changed is the index or the model behind the same name, add `--fresh` to the second command. Lyra can't see such a change, and would show the answers from before it.

## 6. The answers

That the right passage came through doesn't say what the model made of it. End the pipeline in a `generate` stage, and Lyra keeps every answer with the text that the model was given for it. If that stage changes the passages first, or adds a line with the source to each, [tell Lyra what it sends](wrapping-a-rag.md#6-say-what-the-model-was-given). Otherwise the judge calls a source made up that the model had in front of it.

**Lyra has no judge of its own**, so `lyra compare` alone gives no verdict on answers. It says how many wait. Ask Claude to judge them, as [the README](../README.md#the-answers-too) shows. Claude gets the answers in a mixed order and without the names of the settings. Let new agents do it, as Lyra proposes. A judge that has seen the comparison, or the prompts, can tell from an answer which setting it comes from, and may favour one without noticing. There is no verdict before the last answer has its label: whoever could stop earlier could stop when the numbers look good. `lyra answers <project>` shows the result, and so does the same `compare`, which asks nothing twice.

What is counted, for the question "What does the plan cost?", the quote "The plan costs 40." and a model that was given just that:

| Measure | Counts the answers that | Example |
|---|---|---|
| **right** | say what the quote says, in whatever words | "It's 40." |
| **made up** | add at least one thing that the model wasn't given and that somebody could act on: a number, a unit, a name, a step, a source | "It costs $40 a month." The dollars and the month are made up. |
| **small** | add only things that change nothing | "It costs 40. Plans are a common way to pay for software." |
| **not there** | say that the data doesn't have it. Only questions without an answer count. | "The documents don't say." |

An answer can be right and made up at once, as the second one is. Only right and made up get a verdict. If the search missed the passage and the model says that it doesn't know, that is an honest answer and still not a right one. No column counts those, so look at `found` beside `right`.

The page lists the questions that were won and lost on right and made up. The lists in the terminal are about documents and facts.

**When both go up,** the change finds more and invents more. A looser cutoff often does that, since the model gets more weak passages to build on. Each measure has its own verdict, and Lyra doesn't add them up. What a made-up price costs you is yours to say.

**How far to trust the judge.** Claude Opus 5.6 was checked against answers that people had labelled ([the numbers](../specs/v4/evidence/judge.md)). It found something serious in 30 of 30 answers with a wrong number put in, in 19 of 30 in which people had marked unsupported words, and in 5 of 30 without any marks. It called an answer right or not as the person did in 54 of 60. One in ten answers is judged twice, and a note says how often both labels were the same. That shows a steady judge, which isn't the same as a right one. So open the page, read the answers that decided, and look at the words that are marked. If you disagree with a label, tell Claude the answer's id and why: your label counts more than the judge's.

**One answer or several.** A model gives another answer each time, and `--runs 3` asks each question three times. A question still counts once, by its mean. Spend the time on more questions first: thirty new questions say more than thirty questions asked twice. Against a saved result, ask as often as was asked for it. Lyra refuses another number.

**Prompts and models are settings too**, if the function or the hook has a parameter for them:

```toml
[variants.strict_prompt]
args = { generate = { prompt = "strict" } }

[variants.small_model]
args = { generate = { model = "gemma2:9b" } }
```

**If the RAG may answer from general knowledge** when the data has nothing, set `without_a_source` under [`[answers]`](../README.md#answers). Otherwise all of that counts as made up.

### Facts, for CI

A fact is a word or a number that a right answer has to hold. Lyra looks for it by itself:

```toml
[[questions]]
query = "How do fish sleep?"
expect = ["Fish sleep with their eyes open"]
facts = ["eyes open"]
```

The table then has a column `facts`: how many answers hold all of theirs. A fact is found as a whole word or number only, so `7` isn't in `17`. Choose what every right answer must say, however it is put: a number, a name. With `--against`, a question that had its facts and no longer does is lost. This works on a machine without the folder `answers/`, since a saved result says which facts each answer had.

### What the numbers can't say

- **The judge may guess.** It isn't told the settings, but the answers of a looser cutoff come with more text.
- **A comparison with a saved result judges the old answers again**, among the new ones, or a judge that is a little stricter today would make every change look worse. That is about twice the judging.
- **Every measure has its own chance of a false `better`.** With found, silent, rank, right and made up there are five in each comparison. Decide before the run which one counts.

## 7. In CI

`--against` ends with an exit code:

| Exit code | Meaning |
|---|---|
| 0 | No question was lost, or no more than `--allow-lost` says. |
| 1 | More were lost on found, silent and facts together, a question ended in an error, or a score is `worse` or gone for more questions than `--allow-lost` says. Once all answers are judged: right or made up is `worse`. |
| 2 | It couldn't run: a mistake in the manifest, the questions or the command. |

One lost question is enough, whatever the verdict. For a RAG that always gives the same result, a lost question is a fact about that question. The machine needs `projects/`, `questions/` and `results/` from `~/.lyra`. `--save main --replace` keeps the new state once you accept it, and `--json` prints everything that a comparison holds.

Nobody judges answers in CI, so there the exit code goes by the documents, the facts and the scores, and a line says that the answers don't count yet. `lyra answers <project>` ends with the same codes, for a machine on which they were judged.

**A RAG that gives another result each time**, because it asks a language model or a translation service, loses and wins questions without any change. So does one whose vector index is built anew at every start. Measure that first: save a result, compare with it at once, and set `--allow-lost` to what was lost.
