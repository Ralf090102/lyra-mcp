# Board

## v2: building (orchestrated)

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
| 10-real-projects | ready | 08, 09 | 6 | owner | |
| 11-cutover | ready | 10 | 7 | any | Prepared on the local branch `v2/11-cutover`, not merged: it waits for 10 |
| 12-smoke-run | ready | 11 | 8 | owner | |

`ready` = specified and buildable once its dependencies are `done`.

**Account.** `any` tickets need only this repo and its fixtures, so either of the user's Claude accounts can build them. `owner` tickets run Orion and WiQAS, which only the owner's account may read.
