# Board

## v3: building (sequential)

| Ticket | Status | Depends on | Wave | Account | Evidence |
|---|---|---|---|---|---|
| 01-clearer-results | done | none | 1 | any | CI run 52066590331 (`34f4c28`) green on both systems, all ten jobs. 105 worker tests pass on each of Python 3.9, 3.11, 3.12, 3.14 and 3.15. All 3 deliberate breaks noticed. inline · opus · 0 rounds · pass · 0 conflicts |
| 02-question-sets | done | 01 | 2 | any | CI run 52068814777 (`d277eb8`) green on both systems, all ten jobs. All 13 deliberate breaks noticed. inline · opus · 0 rounds · pass · 0 conflicts |
| 03-statistics | done | none | 1 | any | CI run 52068814777 (`d277eb8`) green on both systems, with SciPy's p-values in the frameworks job. The run before it was red: rounding on x86 left 2e-17 where an interval starts at 0; fixed, with a test over 499 sizes. Of 2,000 comparisons of a setting that changes nothing, 2.9% gave a verdict with one variant and 2.1% with three. The simulated power agrees with the plan's table (`evidence/power.md`). All 11 deliberate breaks noticed. inline · opus · 0 rounds · pass · 0 conflicts |
| 04-variants | ready | 01 | 2 | any | |
| 05-comparison | ready | 02, 03, 04 | 3 | any | |
| 06-saved-results | ready | 05 | 4 | any | |
| 07-command-line | ready | 06 | 5 | any | |
| 08-mcp-tools | ready | 07 | 6 | any | |
| 09-docs | ready | 08 | 7 | any | |
| 10-real-run | ready | 09 | 8 | owner | |

## v2: done (orchestrated)

| Ticket | Status | Depends on | Wave | Account | Evidence |
|---|---|---|---|---|---|
| 01-foundation | done | none | 1 | any | CI run 51728005392 green, 6 jobs on Windows and Linux. `smoke_wheel.py`: exit 1 on v1's packaging (`FileNotFoundError … wiqas_query_pipeline.json`), exit 0 after. 75 v1 tests pass. Run 51728658715, with a failing test on purpose: `summary` red. inline · opus · 0 rounds · pass · 0 conflicts |
| 02-contracts | done | 01 | 2 | any | CI run 51728928468 green on both systems. 54 tests pass (`test_manifest`, `test_errors`, `test_shape`), 2 skipped there and run on their own: the Python 3.9 load test, and numpy values (`-m frameworks`). Of 15 deliberate breaks 14 were noticed; the 15th (callables) now has a test. inline · opus · 0 rounds · pass · 0 conflicts |
| 03-worker | done | 02 | 3 | any | CI run 51760696623 (`001d15d`) green on both systems, with the Python 3.9 and real-framework jobs. Two faults showed only on the merged tree and in CI, both about a venv made by `python -m venv`, whose `python.exe` hands Lyra's pipes on twice: a helper process could hide a crash. Fixed for any number of open handles, with a test. orchestrated · opus · 3 rounds + 1 recheck · pass · 0 conflicts |
| 04-http-connector | done | 02 | 3 | any | CI run 51744809453 green on both systems; 129 tests here and 390 on the merged tree. orchestrated · sonnet · 3 rounds · pass · 0 conflicts |
| 05-scan | done | 02 | 3 | any (one check: owner) | CI run 51760696623 (`001d15d`) green on both systems. Owner's check: Orion 0.86 s and WiQAS 0.49 s, with `src.retrieval.retriever:{OrionRetriever,WiQASRetriever}().query` and `src.retrieval.reranker:RerankerManager().rerank_search_results`, and `formatted` pointed out. orchestrated · sonnet · 4 rounds (2 rechecks in the last) · pass · 0 conflicts |
| 06-process | done | 03 | 4 | any | Three green CI runs in a row on the same code: 51760323625 (attempt 1; a rerun of it was cancelled by the next push) and 51760696623 (attempts 2 and 3). On Linux here: the process tests twice, and the crash test 10 of 10 under load. inline · opus · 3 rounds · pass · 0 conflicts |
| 07-engine | done | 02 (03, 04, 06 for the merged-wave test) | 4 | any | CI run 51760696623 (`001d15d`) green on both systems, with the end-to-end test over the real worker (`test_toy_end_to_end.py`). orchestrated · opus · 2 rounds · pass · 0 conflicts |
| 08-cli | done | 05, 06, 07 | 5 | any | CI run 51791668599 (`60b428d`) green on both systems, all ten jobs. On the merged tree here: 755 tests pass, 175 on Linux, 83 worker tests on Python 3.9, and the wheel serves its five tools. `lyra serve` with the real server leaves no worker, whether interrupted or closed (`test_serve.py`). Of the last review's 33 deliberate breaks 30 were noticed. Rounds 2 and 3 failed on an edit during a check; the fourth was approved by the user. Known limits: an edit of `root`, `python` or `env` during a check isn't noticed; `--signatures` fails for a stage that `lyra check` skipped, since it was never recorded. orchestrated · opus · 4 rounds (the first unfinished) · pass · 0 conflicts |
| 09-server | done | 04, 06, 07 | 5 | any | CI run 51779555002 (`0626eca`) green on both systems, all ten jobs. On the merged tree here: 720 tests pass, the wheel serves its five tools, 83 worker tests pass on Python 3.9. D1 on v1's server: only `Error executing tool run_stage`. Of the review's 51 deliberate breaks 41 were noticed; tests added for the ones a client would meet. Known limit: a client that closes stdin and keeps stdout open without reading keeps the server process, not the worker. orchestrated · opus · 1 round · pass · 0 conflicts |
| 10-real-projects | done | 08, 09 | 6 | owner | On the merged tree (`0a201e3`): CI run 51892302757 green on both systems; 755 tests pass here, 83 worker tests on Python 3.9. `lyra check orion` 3 ok (0.7989, then 8.853), `lyra check wiqas` 4 ok (0.5892, then 0.98; `answer_similarity` 0.87), both as v1 recorded. The oracle: `the same` on both, and exit 1 with `k` changed. `orion-api`: exit 0, and the same three texts and scores as `retrieve`. A model that isn't installed: exit 1 on both, with the target's own text. The live tests: 3 passed (Orion), 4 passed (WiQAS). Manifests and hooks have at most 32 lines, `src/` is untouched, and both repos are as they were. Known limits: WiQAS needs about 10 GB of free memory, more than the 8 in the ticket, and Google Translate can change what it finds. inline · opus · 0 rounds · pass · 0 conflicts |
| 11-cutover | done | 10 | 7 | any | CI run 51892802463 (`aa409c5`) green on both systems. Here: 686 tests pass, the same v2 tests as before v1's were deleted; `may_touch.py` exit 0; the search for v1's names and machine paths finds nothing. Every README command was run as written in a fresh clone with its own `LYRA_HOME`, and the output matched. An agent that saw only the README's first screen said what the tool does and for whom. Prepared on the second account, finished on the owner's. inline · opus · 0 rounds · pass · 0 conflicts |
| 12-smoke-run | done | 11 | 8 | owner | All of Claude's checks pass, each with its calls and results in `specs/v2/evidence/smoke.md`; CI run 51894924941 (`d7518c0`) green. The user asked a question of their own in a new session (`smoke.md`, "The user's own question"). inline · opus · 0 rounds · pass · 0 conflicts |

**Review of the whole version** (`dbc65b7..d7518c0`, high): ten findings, seven of them important. All ten are fixed, each with a test that failed before, and so are two more that generated results found in `shape.py`. On `57909e4`: CI run 51896683797 green, all ten jobs; 707 tests pass here, 83 worker tests on Python 3.9, 4 with real frameworks. All of ten deliberate breaks in `shape.py` were noticed; 147,000 generated results gave no counterexample. `lyra check orion` with the installed wheel: 3 ok, with the same scores and mappings as before. `lyra check wiqas` wasn't run again after the review.

`ready` = specified and buildable once its dependencies are `done`.

**Account.** `any` tickets need only this repo and its fixtures, so either of the user's Claude accounts can build them. `owner` tickets run Orion and WiQAS, which only the owner's account may read.
