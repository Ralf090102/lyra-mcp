# Board

## v2: building (orchestrated)

| Ticket | Status | Depends on | Wave | Account | Evidence |
|---|---|---|---|---|---|
| 01-foundation | done | none | 1 | any | CI run 51728005392 green, 6 jobs on Windows and Linux. `smoke_wheel.py`: exit 1 on v1's packaging (`FileNotFoundError … wiqas_query_pipeline.json`), exit 0 after. 75 v1 tests pass. Run 51728658715, with a failing test on purpose: `summary` red. inline · opus · 0 rounds · pass · 0 conflicts |
| 02-contracts | done | 01 | 2 | any | CI run 51728928468 green on both systems. 54 tests pass (`test_manifest`, `test_errors`, `test_shape`), 2 skipped there and run on their own: the Python 3.9 load test, and numpy values (`-m frameworks`). Of 15 deliberate breaks 14 were noticed; the 15th (callables) now has a test. inline · opus · 0 rounds · pass · 0 conflicts |
| 03-worker | ready | 02 | 3 | any | |
| 04-http-connector | ready | 02 | 3 | any | Stopped after 2 failed review rounds, waiting for the user: a header value with non-ASCII letters leaks when the service echoes it as raw bytes. Built on `fc10697`, not merged |
| 05-scan | ready | 02 | 3 | any (one check: owner) | Stopped after 2 failed review rounds, waiting for the user: wrong guesses about inherited constructors in rare class layouts. Built on `3a6f382`, not merged |
| 06-process | ready | 03 | 4 | any | |
| 07-engine | ready | 02 (03, 04, 06 for the merged-wave test) | 4 | any | |
| 08-cli | ready | 05, 06, 07 | 5 | any | |
| 09-server | ready | 04, 06, 07 | 5 | any | |
| 10-real-projects | ready | 08, 09 | 6 | owner | |
| 11-cutover | ready | 10 | 7 | any | |
| 12-smoke-run | ready | 11 | 8 | owner | |

`ready` = specified and buildable once its dependencies are `done`.

**Account.** `any` tickets need only this repo and its fixtures, so either of the user's Claude accounts can build them. `owner` tickets run Orion and WiQAS, which only the owner's account may read.
