# 13 The real run

With the installed wheel, as a user has it, and Orion on a copy of its data as in 11.

## Steps
1. **Settings and expectations are committed before the run.** The first row is Orion's chat page as it is: cutoff -3, prompt `chat`. The variants, all in one call: cutoff -5, cutoff -8, and the prompt `chat_says_so`. 108 questions, one answer each.
2. **It is stopped once** in the middle, by killing the process, and goes on.
3. **Fresh agents judge** through the tools. Then the verdicts, as they are; `can't tell` is a valid outcome.
4. **A new Claude session** gets "Would a looser cutoff make Orion's answers better?" and nothing else. It uses the tools, and claims no more than the verdict.
5. **The gate:** the result is saved, Orion's copy unchanged, and compared with it: what the exit codes of `compare` and `lyra answers` are, and how much changes by chance alone. Then with the prompt cut down on purpose: `worse`.
6. **How long and how much:** the time of asking, the time of judging, and the tokens.
7. **A bug sweep** over the version, as in v3.
8. The user hears the outcome in words that Orion's plan can use. Orion's files aren't changed.

## Evidence
`specs/v4/evidence/real-run.md`: commands, tables, and no question, quote, passage, answer or path. A script searches it for them.

## Limits
Look at the free memory first. By the experiment's numbers this is 331 answers at about 5 s each and 432 searches, about 33 minutes. The user agreed to about 30 for a comparison, so they hear it before it starts. Ollama is ended afterwards if it wasn't running before.

**May touch:** `specs/v4/evidence/`, `specs/board.md`, `specs/backlog.md`

**Must not touch:** `src/` (a fault found here is fixed under the ticket it belongs to), and anything in Orion's repo or data
