"""Stdlib-only fake runner script used by test_subprocess_adapter.py.

Mimics the runner-script contract (see
src/lyra/core/subprocess_adapter.py's module docstring) without needing a
real wrapped project. Behavior is selected via a "mode" key in the stdin
JSON payload, so a single fixture script can exercise every path
run_subprocess_stage needs to handle:

  mode="echo"          -> {"ok": true, "data": {"echoed": <payload>}}
  mode="fail"          -> {"ok": false, "error": {"type": "ValueError", "message": "..."}}
  mode="bad_json"      -> prints non-JSON to stdout
  mode="extra_stdout"  -> prints a stray line before the JSON envelope (contract violation)
  mode="crash"         -> raises before it can build any envelope -> non-zero exit
  mode="sleep"         -> sleeps past whatever timeout the caller set, to exercise TimeoutExpired
"""

from __future__ import annotations

import json
import sys
import time


def main() -> int:
    raw = sys.stdin.read()
    payload = json.loads(raw)
    mode = payload.get("mode", "echo")

    if mode == "crash":
        raise RuntimeError("simulated crash before any envelope could be built")

    if mode == "sleep":
        time.sleep(5)
        print(json.dumps({"ok": True, "data": {}}))
        return 0

    if mode == "bad_json":
        print("this is not json")
        return 0

    if mode == "extra_stdout":
        print("stray log line that should not be here")
        print(json.dumps({"ok": True, "data": {"echoed": payload}}))
        return 0

    if mode == "fail":
        print(json.dumps({"ok": False, "error": {"type": "ValueError", "message": "simulated failure"}}))
        return 0

    # mode == "echo" (default)
    print(json.dumps({"ok": True, "data": {"echoed": payload}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
