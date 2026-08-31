"""Shared stdlib-only harness driving a runner script's persistent-worker
request loop — the other half of core/worker_pool.py's NDJSON protocol
(see that module's docstring for the wire shape).

Deliberately project-agnostic and living outside any single adapter's
folder, same convention as shim_io.py: runner scripts execute under the
*target project's own* interpreter, not Lyra's, so they reach this module
via an explicit sys.path addition (see any runner script's own import
block), not `import lyra...`.

Splits what used to be one linear "import, construct, run, print, exit"
runner script into two callables:
  - setup() -> ctx        run once, before the loop — put a wrapped
                           project's model/index loading here so it's paid
                           once per worker lifetime, not once per call.
  - handle(ctx, payload)  run once per request, using the warm ctx from
                           setup() — put the actual query/rerank/eval call
                           here. Returning normally succeeds; raising any
                           Exception subclass reports {"ok": false, ...}
                           for that one request without killing the worker.
                           Raising something that ISN'T an Exception (e.g.
                           calling sys.exit(), which raises SystemExit) is
                           NOT caught here — it terminates the whole worker
                           process, surfaced to the caller as
                           SubprocessExitError. That's intentional: it's
                           the only way left to represent "this worker
                           itself is unrecoverably broken" versus "this one
                           request failed but the worker is still healthy".
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable
from typing import Any

from shim_io import redirect_fd_stdout_to_stderr


def run_worker_loop(setup: Callable[[], Any], handle: Callable[[Any, dict], dict]) -> int:
    sys.stdout.flush()
    sys.stderr.flush()

    # Duplicate the REAL stdout fd before redirecting fd 1, so this loop
    # keeps a genuine channel to write framed responses through for its
    # entire lifetime, even though fd 1 itself stays pointed at stderr's
    # target permanently below. This matters because a wrapped project's
    # own per-call logging (e.g. WiQAS's rich Console during an actual
    # .query() call, not just at import time) needs the redirect active
    # for every handle() call, not just setup() — confirmed against
    # today's one-shot scripts, where the redirect already wraps the
    # actual query/rerank call, not just the import block.
    real_stdout = os.fdopen(os.dup(1), "w", encoding="utf-8")

    with redirect_fd_stdout_to_stderr():  # entered ONCE for the whole process lifetime
        ctx = setup()
        for line in iter(sys.stdin.readline, ""):  # stdin EOF ends the loop naturally
            line = line.strip().lstrip("﻿")  # tolerate a UTF-8 BOM, same as every one-shot runner did
            if not line:
                continue
            req = json.loads(line)
            try:
                data = handle(ctx, req["payload"])
                envelope = {"id": req["id"], "ok": True, "data": data}
            except Exception as e:  # noqa: BLE001 - reported to the caller, not a worker crash
                envelope = {
                    "id": req["id"],
                    "ok": False,
                    "error": {"type": type(e).__name__, "message": str(e)},
                }
            real_stdout.write(json.dumps(envelope) + "\n")
            real_stdout.flush()

    return 0
