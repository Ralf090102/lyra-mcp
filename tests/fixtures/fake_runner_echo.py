"""Stdlib-only fake runner script used by test_subprocess_adapter.py and
test_worker_pool.py.

Speaks the persistent-worker NDJSON protocol described in
src/lyra/core/worker_pool.py's module docstring directly (not via
adapters/_shared/runner_loop.py) since two of its modes need to violate
that protocol on purpose (bad_json, extra_stdout) to exercise
PersistentWorker's/run_subprocess_stage's error handling — the shared
harness always writes a well-formed envelope, so it can't simulate these.

Behavior is selected via a "mode" key in each request's payload, so a
single long-lived fixture process can exercise every path the worker pool
needs to handle across repeated requests to the SAME worker:

  mode="echo"          -> {"id": n, "ok": true, "data": {"echoed": <payload>, "pid": <int>}}
  mode="fail"          -> {"id": n, "ok": false, "error": {"type": "ValueError", "message": "..."}}
  mode="bad_json"      -> writes a non-JSON line (contract violation)
  mode="extra_stdout"  -> writes a stray line before a valid envelope (contract violation)
  mode="crash"         -> exits the whole process before any envelope (uncaught SystemExit)
  mode="sleep"         -> sleeps past whatever timeout the caller set, to exercise a hung call
  mode="wrong_id"      -> responds with a deliberately mismatched id (protocol desync)

Every echoed response includes os.getpid() so tests can assert worker
reuse (same pid across calls) or a fresh respawn (a different pid) without
timing-based guessing.
"""

from __future__ import annotations

import json
import os
import sys
import time


def main() -> int:
    for line in iter(sys.stdin.readline, ""):
        line = line.strip()
        if not line:
            continue
        req = json.loads(line)
        req_id = req["id"]
        payload = req["payload"]
        mode = payload.get("mode", "echo")

        if mode == "crash":
            print("simulated crash before any envelope could be built", file=sys.stderr, flush=True)
            sys.exit(1)

        if mode == "sleep":
            time.sleep(5)
            print(json.dumps({"id": req_id, "ok": True, "data": {}}))
            sys.stdout.flush()
            continue

        if mode == "wrong_id":
            print(json.dumps({"id": req_id + 999, "ok": True, "data": {}}))
            sys.stdout.flush()
            continue

        if mode == "bad_json":
            print("this is not json")
            sys.stdout.flush()
            continue

        if mode == "extra_stdout":
            print("stray log line that should not be here")
            print(json.dumps({"id": req_id, "ok": True, "data": {"echoed": payload, "pid": os.getpid()}}))
            sys.stdout.flush()
            continue

        if mode == "fail":
            print(json.dumps({"id": req_id, "ok": False, "error": {"type": "ValueError", "message": "simulated failure"}}))
            sys.stdout.flush()
            continue

        # mode == "echo" (default)
        print(json.dumps({"id": req_id, "ok": True, "data": {"echoed": payload, "pid": os.getpid()}}))
        sys.stdout.flush()

    return 0


if __name__ == "__main__":
    sys.exit(main())
