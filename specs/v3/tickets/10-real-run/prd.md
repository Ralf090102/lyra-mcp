# 10 A real run on Orion

Owner's account only. Read-only towards Orion. With the installed wheel, as a user has it.

## Steps
1. **Questions:** at least 80 with an answer and at least 20 without, half of the latter near misses on the documents' own subjects. Each of the 80 is written for another passage, drawn with a fixed seed. The passages are drawn from Orion's index, because its sources were copied from many places and the index shows which passages there are; what ingestion lost can't be seen this way, and the evidence says so. None of the spike's 24 passages is used again. The set stays in `~/.lyra/questions/orion.toml` and never enters this repo.
2. **Confirm one setting, chosen before the run.** The spike chose it: 20 candidates, no diversity step, and a cutoff of −3 through a hook, since Orion refuses values below 0. One comparison, one variant. If the setting wins as often as in the spike, 80 questions show it with a chance of about 94%. `can't tell` is a valid outcome and is reported as such.
3. **Then look around:** the other settings of the spike in one call, reported as exploration.
4. **The oracle:** `scripts/oracle.py` gets a mode that reads the question set and calls Orion's functions directly, importing nothing from Lyra. Found, silent and the ranks are equal for the baseline and the variant of step 2.
5. **The gate,** in a copy of the Lyra home: save, then `--against` with nothing changed: exit 0, nothing lost. Then with `k = 1` in the copy's manifest: exit 1.
6. **A new Claude session** gets "Would more candidates make Orion's retrieval better?" and nothing else. It should run a comparison, and its answer should claim no more than the verdict.
7. `examples/orion/` gets the variant of step 2 and its hook, with placeholder paths.
8. **WiQAS** isn't run. `compare` over an `evaluate` stage is proven with the toy project. A run on WiQAS needs about 10 GB of free memory and happens only if the user offers it.

## Evidence
`specs/v3/evidence/real-run.md` has the commands and the tables. **No query, quote, document text, answer or path:** the repo is public. A script searches the file for every query and quote of the set.

## Limits
Orion takes 1 to 2 GB; look at the free memory first. Never start Orion's API with its real data folder.

**May touch:** `scripts/oracle.py`, `examples/orion/`, `specs/v3/evidence/`, `specs/board.md`, `tests/integration/test_live_orion.py`

**Must not touch:** `src/` (a fault found here is fixed under the ticket it belongs to)
