---
version: 3
status: done
build: sequential
---

# Lyra v3: say whether a change made a RAG better

## Goal
Run a project's own questions under several settings, and be told which setting finds the right passages more often, which step loses them, and when there are too few questions to say.

## Why now
- In the user's first real question through Lyra, Claude got a poor result, tried seven calls by hand, and ended with "the cutoff looks too strict, but I haven't checked". Lyra could run every stage and had no way to answer that.
- A spike on 2026-12-26 (`evidence/spike.md`) answered it in under two minutes with 24 questions. It also refuted the first guess, which came from reading the target's code.
- The same spike shows what a measuring tool gets wrong when it is naive. The best setting won three questions and lost none, which is no proof at 24 questions (p = 0.25). And removing the cutoff looked like a clear gain until questions without an answer were added: then it returned passages for all 12 of them.

## In scope
1. **Question sets:** one TOML file per project. A question names a quote that the right passage contains, or says that nothing in the data answers it.
2. **Variants:** named settings in the manifest: other arguments, other steps, other environment variables.
3. **Comparison:** found, silent, rank and scores per variant; where each lost passage was lost; a verdict per variant and measure, which may be "can't tell".
4. **Saved results:** compare the RAG as it is now with how it was before a change to its code or its index.
5. **`lyra compare`**, with an exit code for scripts and CI.
6. **Two MCP tools:** `compare` and `add_questions`.
7. **Results that explain themselves:** the arguments used, how many documents a step was given, the function's own docstring, shorter errors.
8. **A real run on Orion** with at least 80 questions, checked against a script that doesn't use Lyra.

## Non-goals
- Finding the best setting by itself. The caller names the variants.
- Judging answers with a language model. A target's own `evaluate` stage gives scores, and Lyra compares those.
- Writing questions inside Lyra. Claude or the user writes them; `docs/measuring.md` says how.
- Ingestion. Another chunk size is measured by saving a result, ingesting again by hand, and comparing.
- Charts, web pages, PyPI.

## Decisions
- **A passage is right by what it says, not by its id.** Ids change with every re-chunking, which is one of the changes worth measuring. Beat: lists of document ids.
- **Only letters and digits count when a quote is looked up.** Orion's index holds "in formation" for "information", and PDF text breaks words at line ends. Beat: ignoring white space only.
- **Questions without an answer are part of the set.** Without them, every setting that returns more looks better.
- **Found and silent are reported side by side, never as one number.** How much a wrong passage costs is the user's call.
- **A verdict needs p ≤ 0.05 in an exact paired test**, for each measure on its own, corrected for the number of variants in the call (Holm). Otherwise it is `can't tell`. So a setting that changes nothing is called better or worse in at most 5% of calls per measure, and more often for somebody who looks at many measures or calls again and again. The docs say so. Beat: a bare table, from which a reader picks the highest number.
- **Environment variables come from the manifest only.** A tool call names a variant and never sets a variable (v2's rule on what a call may choose).
- **A comparison has the project to itself,** and a project has one Python process at a time within one Lyra. A variant with its own environment needs a new process; the old one ends first. WiQAS fills 9 GB, so two at once would end in a crash. Beat: variants in parallel, and other calls in between.
- **An error counts for neither side.** Beat: counting it as not found, which would make a baseline that timed out prove a variant better.
- **A tool call can't replace a saved result.** Only the command line can.
- **No text of a document and no question in saved results.** They hold hashes, ranks, counts and times, as v2's lock does.

## Outside checks
- **Metrics (10):** a script that imports nothing from Lyra calls Orion directly and gets the same found, silent and ranks.
- **Statistics (03):** the p-values equal SciPy's, and 2,000 comparisons of a setting that changes nothing, on one measure, give "better" or "worse" in at most 5%.
- **Use (10):** a new Claude session, asked whether a setting is better, runs a comparison and claims no more than the verdict says.

## Terms
Those of v2, and:
- **Question set:** a project's questions, each with its quotes.
- **Quote:** words from the passage that answers a question. A document that contains one of the question's quotes is a **right** document.
- **Document step:** a step of kind `retrieve` or `rerank`.
- **Found:** the last document step returned a right document.
- **Silent:** for a question without an answer, that step returned nothing.
- **Won, lost:** right under one row and not under the other.
- **Baseline:** the pipeline with the manifest's own arguments and environment.
- **Variant:** a named change to the baseline.
- **Verdict:** `better`, `worse` or `can't tell`, against the baseline.

## Spec review (2026-12-26)
A fresh critic returned 30 points, 21 of them important, several with a simulation or a line of code. The surprising ones were checked. All were taken. Those that changed the design: a comparison has the project to itself (04); errors leave the pairs (05); a tool call can't replace a saved result, and saving loads the code anew (06, 08); at most one question per passage (09); the real run confirms one setting chosen before it (10).

## Amendments
- **2026-12-27, 09:** it also touches `CHANGELOG.md`, which the ticket forgot, and `tests/integration/test_stdio.py`, whose test runs the README's tool examples; the two new tools have theirs there. The toy's question set is a file of its own, `docs/toy-questions.toml`, so that a reader can copy it.
- **2026-12-27, 09:** the advice on quotes follows the finished code. Only letters and digits are compared, so a hyphen at a line's end does no harm. A page number inside the quote does, and so does a number at either end of it.
- **2026-12-27, 02, from the bug sweep:** two questions are the same if their words are. Compared by letters and digits only, `What is C++?` and `What is C#?` were one question, and a file with both couldn't be read. Quotes are compared as before.
- **2026-12-27, 06 and 07, from the bug sweep:** `--save` with `--against` is refused when the saved result lacks some of today's questions, since the new result would lack them for good. And `--against` ends with 1 when there is nothing left to judge by, such as a score that the pipeline no longer returns.
- **2026-12-27, 05, from the reader's test of 09:** the note on a missing verdict says when the set is too small for one.
- **2026-12-28, 02, from the second bug sweep:** a sign that is part of a word makes another question, so `A- blood` isn't `A blood` and `.NET` isn't `NET`. Signs that only join, end or enclose words still don't count.
- **2026-12-28, 07, from the second bug sweep:** for a pipeline with scores only, a question that has lost its score counts as lost for `--against`, and `--allow-lost` covers it. Before, one question that still had the score was enough to pass.
- **2026-12-28, 10:** its step 2 returns up to 3 passages, as the owner's manifest says. The spike's own manifest said 5.
- **2026-12-28, 02, from generated input:** quotes and brackets don't count around a number either, so `(1.5)` is `1.5`. Between two digits they do, as in `5'11`.
- **2026-12-28, 06, from generated input:** `--save` is refused, before anything runs, when a variant needs a `reference` that some of the questions lack and the pipeline itself could be asked them. The saved result would lack those questions, and only a note said so.
- **2026-12-28, 02, a simpler rule, agreed by the user:** two questions are the same only if nothing but capitals, white space and the signs that end them differs. This replaces the three entries above on this rule, of 2026-12-27 and twice of 2026-12-28. Every review had found another pair of different questions, or a repeat, that the rule got wrong, each time by judging what a sign inside a question means. A repeat that is missed counts twice; two questions taken for one make the whole set unreadable. So questions that differ in a comma, a hyphen or a kind of quotation mark are two questions now. Quotes are compared with documents as before.

## Post-release
**2026-12-31, the user's own trial.** In a new session, the user asked Claude for a setting that makes Orion's retrieval better.

- **What it did:** two comparisons over the 108 questions. The first asked for `wider`, which gave the same result as the pipeline as it is, because Orion has had those settings as its defaults since 2026-12-28. The second had three variants in one call: more passages, a looser cutoff for the reranker, and both.
- **What it found:** with the cutoff at -8 instead of -3, 76 of 84 right passages instead of 66 (`better`, p = 0.004), and silent for 11 of 24 questions instead of 18 (`worse`, p = 0.047). Five passages instead of three, with the cutoff as it is: `can't tell`.
- **How it decided:** by the answers. It had Orion's model answer the 7 questions that were no longer silent, twice each. For 3 of them the model added facts from outside the documents. So its advice was to keep -3.
- **What held:** it reported each verdict as it was, put the variants into one call, said that a winner needs new questions, and changed nothing in Orion. Its row for Orion as it is (82 after retrieve, 66 found, 18 silent) equals the result saved on 2026-12-29.
- **What Lyra couldn't do:** measure answers. That part ran in a script that Claude wrote, outside Lyra, and Claude judged the answers by reading them. Orion's own plan had left the cutoff open for the same reason.
- **What cost time or was misread:** nothing said that `wider` changed no question, so Claude searched Orion's code for the cause. And it held the number of variants against a p-value that was already corrected for it.

What follows for Lyra is in `specs/backlog.md`.
