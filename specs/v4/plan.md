---
version: 4
status: done
build: sequential
---

# Lyra v4: say whether a change makes the answers better

## Goal
Ask a project's own questions under several settings, and be told under which one more answers are right, and whether more of them are made up.

## Why now
- In the trial of v3, Claude showed that a looser cutoff finds 76 of 84 right passages instead of 66. Whether that is worth it depended on what the model does with weak passages, and Lyra couldn't say. Claude wrote a script of its own and judged 17 answers by reading them.
- Orion's plan had left its cutoff open for the same reason, and its next version waits for this one.
- An experiment on 2026-12-31 (`evidence/experiment.md`) settled what could have been argued about for long: a local model of 9 billion parameters is no judge for this, Claude is a usable one, and one answer per question is nearly enough.

## In scope
1. **Small fixes** from the trial: a note for a variant that changes nothing, what p is corrected for, scores of which lower is better, yes/no scores, and an exit code that hears a worse score.
2. **What the model was given:** a generate stage hands over the exact text that its model saw.
3. **Kept answers:** on the user's machine, so that a run that was stopped goes on, and answers can be read and judged later.
4. **Facts:** words that a right answer must hold, checked without a judge, for CI.
5. **Judging by Claude**, without the names of the settings, with the added words quoted, and with some answers judged twice.
6. **Answers in `compare`:** right and made up with a verdict, small additions and "says it isn't there" as counts, several answers per question if asked for.
7. **A page** with the answers that decided the verdict, side by side.
8. **The command line and the MCP tools** for all of it.
9. **The judge measured** against answers that people labelled, with the final rules.
10. **Orion's example, oracle and live tests** as Orion is now, and a real run on it.

## Non-goals
- A judge built into Lyra, local or paid. A project can bring its own as an `evaluate` stage.
- Judging in the terminal. Lyra calls no language model of its own.
- One number for right and made up together.
- A history of all runs. The newest and those that a saved result points to are kept.
- Several judges at once.
- Changing Orion. A better prompt is tried in a hook, and Orion's backlog hears what came out.
- WiQAS.

## Decisions
- **Claude judges, and isn't told which setting an answer comes from** (user). Beat: `gemma2:9b`, which flagged 8 of 9 answers that rightly said "it isn't there", and a paid API.
- **Made up means a serious addition:** one that could change what somebody does or believes about the thing they asked (user). Small ones are counted and never decide. Beat: counting every addition, which made up half of the flags among answers that were fine.
- **Right is checked against the question's quote** (user), and additions against what the model was given. So an answer can be right and made up at once: the model knew it, and the documents it got didn't say it.
- **The judge names the words, and Lyra looks for them in the answer** (user): for each addition, for `right` and for `not_there`. Only `wrong` can't be shown by words.
- **A judge's labels don't move to another run; the user's do.** The answers of a saved result are judged again among the new ones, not marked as old. Beat: keeping their labels, which saves half of the judging, but a judge that is a little stricter than the last one then makes every change look worse.
- **Verdicts on the answers for right and made up only** (user). Each further measure has its own chance of a false one.
- **No verdict on the answers until all are judged.** Otherwise a judge that stops when the result looks good would decide.
- **One answer per question by default** (user). With several, a question still counts once, by its mean.
- **An answer isn't asked for again if nothing that its stage gets has changed.** It is taken over from the baseline. Beat: asking anyway, which adds chance and time.
- **Kept answers hold texts**, unlike v3's saved results, which still don't. They lie in `~/.lyra/answers` only.
- **Asking the same again goes on** (user). If nothing is left to ask, the kept run is shown, and a line above the table says so and from when it is. A new start takes `--fresh`.
- **Asking always starts the target anew,** so that no answer of old code is kept as one of the new.
- **One in ten answers is judged twice** without saying so (user), and an agreement under 90% is told.
- **The user's label counts more than Claude's** (user), and is marked as theirs.

## Outside checks
- **The judge (10):** 120 answers that people labelled and 30 with a planted mistake, none of them used to write the rules.
- **Statistics (06):** 2,000 comparisons of a setting that changes nothing, with answers as uneven as in the experiment, give a verdict in at most 5% for each measure. A second simulation shows that counting each answer as a question would fail this.
- **What the model was given (11):** for all 108 questions, the text in the hook equals the text that Orion's own generator sends to its model, and what the judge gets is all of it but the instructions and the question.
- **Use (13):** a new Claude session, asked whether a setting gives better answers, runs the comparison, judges, and claims no more than the verdict says. The user reads the page and says whether they agree.

## Terms
Those of v3, and:
- **Answer step:** the last step of kind `generate` in a pipeline.
- **Given:** the text that the model had in front of it, besides the question and its instructions.
- **Addition:** a fact in an answer that the given text doesn't state, or contradicts. A source, link or page number that isn't in it is one too.
- **Serious, small:** see Decisions. The rules for the judge have examples (05).
- **Label:** what the judge says of an answer: what it does (`right`, `wrong`, `not there`), and its additions.
- **Run:** the kept answers of one comparison, with their labels.
- **Judged:** every answer of the run has a label.

## Amendments
- **2026-12-31, ticket 06:** `engine.py` was to be left alone there. `Trial` got two properties, the manifest and the hooks file as they were when it opened, and `start_anew()`. Without them the fingerprint could be of another state of the files than the one that was run.
- **2026-12-31, ticket 07:** two files that were to be left alone changed, so that nothing is written twice. `judging.py` says where the judge's words are in an answer, as it already looked for them, and which answers got two labels. What the terminal's table and the page have in common moved from `cli.py` to a new `report.py`.
- **2026-12-31, ticket 09:** `cli.py` was to be left alone there, and got a fix: `--json` crashed as soon as a question had facts. In an MCP result, `unfinished` is now an object with the rows in it, and no longer a list.
- **2026-12-31, ticket 10:** the first check of the judge missed one bar: it called 8 of 30 answers serious that people had left unmarked, and 5 are allowed. The rules were changed the one time that the ticket allows: what the question itself says is no addition, and a conclusion or a benefit that goes only a little further than what was given isn't serious. The whole check is made again with new answers. Besides, words are now found where a footnote's number has run into them. A short answer in the check has up to 700 characters; only 25 questions have one of up to 500 with a number in it.
- **2026-12-31, ticket 11:** the copy of Orion's index is changed once before it is used: its search graph is written to disk. Orion builds it anew at every start, and then finds slightly different passages, so no comparison letter by letter could hold. Orion's `temp` folder goes to the copy as well, since a search writes into it. The example has a third variant, `says_so`, for the stricter prompt that ticket 13 measures.
- **2026-12-31, ticket 13, from the bug sweep:** a comparison with a saved result is refused if its questions were asked another number of times. The mean of three answers lies nearer to the middle than a single answer, so chance alone would look like a change. If files of the RAG's repo change while it is asked, a note names them, since the same comparison would then ask everything again. A file `last` beside the runs says which one is to be judged and shown.

## Post-release
- **2027-01-01, the first user-check of ticket 13:** the user read ten answers that decided, drawn at random, and agrees with all ten labels.
- **2027-01-01:** Orion took over the stricter prompt ([its pull request 7](https://github.com/Ralf090102/Orion/pull/7)). So the example no longer has the variant `says_so`, whose rule would be in the prompt twice. The next question there is whether a cutoff of -8 is better together with that prompt.
