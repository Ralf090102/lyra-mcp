# Experiment, 2026-12-31

Can answers be measured, who can judge them, and how often must a question be asked? Run on Orion (`1d62770`) with a copy of its index, before v4 was designed. No question, quote, passage or answer is in this file, since the repo is public.

**Setup.** 23 of the 108 questions: all 13 without an answer in the documents that get passages at a cutoff of -8, and 10 with one, drawn with a fixed seed. Each was answered three times by Orion's model (`mistral:latest`, temperature 0.7) from the prompt of its API and from that of its chat page: 138 answers. The passages were those of cutoff -8, up to five.

## The cutoff, by passages
All 108 questions, up to five passages, as Orion's API asks:

| Cutoff | Found (of 84) | Silent (of 24) | Questions whose passages differ from those at -3 |
|---|---|---|---|
| -3 (Orion's) | 67 | 18 | |
| -5 | 72 | 14 | 44 |
| -8 | 78 | 11 | 71 |
| none | 79 | 0 | 89 |

## Who can judge
"Caught": the judge says that an answer adds something, and so does the reference. "False alarms": only the judge says so.

**Against people.** 60 answers from RAGTruth (MIT licence; test part, question answering, 30 with words that people marked as unsupported and 30 without):

| Judge | Caught | False alarms |
|---|---|---|
| Claude (Opus 5.6), blind | 28 of 30 (79-98%) | 6 of 30 (10-37%) |
| the same, serious additions only | 14 of 30 | 2 of 30 |
| `gemma2:9b`, sentence by sentence | 23 of 30 (59-88%) | 7 of 30 (12-41%) |
| `mistral`, sentence by sentence | 9 of 30 (17-48%) | 6 of 30 (10-37%) |
| `gemma2:9b`, the whole answer at once | 30 of 30 | 30 of 30 |

The people marked 23 of the 30 as evident and 7 as subtle, which says how plainly something is unsupported, not how much it matters. Claude flagged 21 of the 23, 10 of them as serious, and all 7, 4 of them as serious.

Claude read all 60 in 78 seconds. `gemma2:9b` needs 23 seconds for one answer, sentence by sentence.

**On 40 of Orion's answers.** The reference is a set of labels that the user made with the help of a model, so it is no human reference. Two Claude labellers, who saw neither these labels nor each other's, both flagged all 18 answers that the reference calls made up, and more besides, mostly small additions. Counting only what the second one called serious, 37 of 40 agree with the reference. The two agree with each other on 38 of 39. `gemma2:9b`, sentence by sentence, caught 16 of 18 with 8 false alarms, and all 8 were among the 9 answers that rightly say that the documents don't have it.

## How often to ask
By the second labeller, over the 46 pairs of question and prompt: a single answer differs from the majority of its three, on whether something serious was made up, in 5 of 138.

## What Orion does
Without an answer in the documents, 13 questions, three answers each:

| Prompt | Says that it isn't there | Makes up something serious | ... in most of the three answers |
|---|---|---|---|
| API | 31 of 39 | 22 of 39 | 7 of 13 questions |
| chat page | 14 of 39 | 27 of 39 | 9 of 13 questions |

The first difference holds by question (7 to 0, p = 0.016), the second doesn't (1 to 3, p = 0.375). For 5 questions with an answer that only the looser cutoff finds, nothing serious was made up in 30 answers.

## What it settles
- **Claude judges, without being told the setting.** A local judge of this size punishes the answers that a RAG should give when it knows nothing.
- **One answer per question** is the default. More questions say more than more answers.
- **Serious and small additions are kept apart.** Only the serious ones count for the verdict.
- **The judge has to see exactly what the model was given.** The first version of the labelling page left out the source lines of the chat prompt, and right citations would have counted as made up.
- **Skipping questions whose passages are the same** saves 37 of 108 between -3 and -8, and 64 between -3 and -5.
- **A run has to survive being stopped.** This one was, by accident, and went on because each answer had been written at once.

## What it doesn't show
Whether answers at -3 are better than at -8 as a whole: the answers here are all from -8. One model wrote them, one kind of model judged them, and 23 questions are few.

## The 60 public answers
Their numbers in RAGTruth's `response.jsonl`, so that a later check can leave them out: 12231, 12233, 12241, 12297, 12299, 12333, 12435, 12461, 12518, 12524, 12554, 12691, 12692, 12695, 12904, 13043, 13105, 13156, 13157, 13162, 13295, 13338, 13363, 13440, 13531, 13910, 14133, 14134, 14135, 14292, 14380, 14396, 14702, 14717, 14764, 14856, 15008, 15011, 15174, 15344, 15735, 15902, 15927, 15929, 16155, 16464, 16467, 16561, 16637, 16664, 16686, 16771, 16775, 16796, 16878, 16883, 16890, 16895, 17101, 17280.
