# Board

## v2: building (orchestrated)

| Ticket | Status | Depends on | Wave | Account | Evidence |
|---|---|---|---|---|---|
| 01-foundation | done | none | 1 | any | CI run 51728005392 green, 6 jobs on Windows and Linux. `smoke_wheel.py`: exit 1 on v1's packaging (`FileNotFoundError … wiqas_query_pipeline.json`), exit 0 after. 75 v1 tests pass. Run 51728658715, with a failing test on purpose: `summary` red. inline · opus · 0 rounds · pass · 0 conflicts |
| 02-contracts | done | 01 | 2 | any | CI run 51728928468 green on both systems. 54 tests pass (`test_manifest`, `test_errors`, `test_shape`), 2 skipped there and run on their own: the Python 3.9 load test, and numpy values (`-m frameworks`). Of 15 deliberate breaks 14 were noticed; the 15th (callables) now has a test. inline · opus · 0 rounds · pass · 0 conflicts |
| 03-worker | ready | 02 | 3 | any | Stopped after 2 failed review rounds, third round approved by the user. Round 2: a second module that sets an event loop policy cuts earlier async stages off from their loop, for good. The spec's one loop per worker can't serve such modules. All round 1 findings are gone. Built on `1c4dd2b`, not merged |
| 04-http-connector | done | 02 | 3 | any | CI run 51744809453 green on both systems; 129 tests here and 390 on the merged tree. orchestrated · sonnet · 3 rounds · pass · 0 conflicts |
| 05-scan | ready | 02 | 3 | any (one check: owner) | Stopped after 3 failed review rounds; a last one approved by the user. Round 3: an abstract base class can be the active first choice, two dataclass forms are called unbuildable though they build, and two notes give a wrong reason. All earlier findings are gone. Built on `d20a32e`, not merged |
| 06-process | ready | 03 | 4 | any | Stopped after 2 failed review rounds, third round approved by the user. Round 2: with a venv made by `python -m venv`, a call within about 2 ms of a worker's death fails; Ctrl+C on the calling thread at a bad moment leaves a process or locks the connector; on Linux a released process id can be signalled after a crash. Seven of nine round 1 findings are gone. Built on `1f1e7aa`, not merged |
| 07-engine | ready | 02 (03, 04, 06 for the merged-wave test) | 4 | any | Passed its second review (`a929fd5`) and merged. The test over the real worker waits for 03 and 06 |
| 08-cli | ready | 05, 06, 07 | 5 | any | |
| 09-server | ready | 04, 06, 07 | 5 | any | |
| 10-real-projects | ready | 08, 09 | 6 | owner | |
| 11-cutover | ready | 10 | 7 | any | |
| 12-smoke-run | ready | 11 | 8 | owner | |

`ready` = specified and buildable once its dependencies are `done`.

**Account.** `any` tickets need only this repo and its fixtures, so either of the user's Claude accounts can build them. `owner` tickets run Orion and WiQAS, which only the owner's account may read.
