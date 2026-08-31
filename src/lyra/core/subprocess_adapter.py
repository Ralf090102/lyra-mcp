"""Shared subprocess-boundary helper.

This module has zero knowledge of WiQAS, Orion, or any other wrapped
project — it only knows about interpreters, runner scripts, working
directories, and JSON. That's deliberate: it's the reusable seam every
subprocess-backed adapter calls into (see src/lyra/adapters/wiqas/), and
the same helper is what Orion's future adapter (Lyra Phase 3) reuses
unchanged.

Runner-script contract (enforced on both ends of the boundary):
  - The runner script reads exactly one JSON object from stdin.
  - The runner script writes exactly one JSON object to stdout, either:
      {"ok": true, "data": {...}}
    or
      {"ok": false, "error": {"type": "...", "message": "..."}}
  - Anything else on stdout (stray prints, warnings, progress bars) is a
    contract violation the runner script must avoid — logs/diagnostics
    belong on stderr.
  - Exit code 0 in *both* the ok and the handled-error case. A non-zero
    exit code means the runner crashed before it could even build a JSON
    error envelope (e.g. the import block itself failing), surfaced here
    as SubprocessExitError with the raw stderr attached.

run_subprocess_stage(target, payload) -> dict is the whole public surface
adapter code calls (see e.g. adapters/wiqas/retrieval.py) — its signature,
return type, and exception contract are the stable seam that keeps every
concrete stage's run() method, and their unit tests, unaware of what
executes a call underneath it. As of the persistent-worker rework, that's
a long-lived worker process per (interpreter, runner_script, cwd,
extra_env), reused across calls instead of spawned fresh each time — see
core/worker_pool.py's module docstring for the wire protocol and lifecycle
this delegates to.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from lyra.core.errors import SubprocessExitError, SubprocessOutputError
from lyra.core.worker_pool import WorkerCrashedSignal, evict, get_or_create_worker


@dataclass(frozen=True)
class SubprocessTarget:
    """Describes where and how to run a runner shim script."""

    interpreter: Path
    """The target project's own interpreter (e.g. WiQAS's venv python)."""

    runner_script: Path
    """The shim script, bundled inside lyra-mcp, to invoke by path."""

    cwd: Path
    """The target project's repo root.

    Set as the subprocess's working directory so the target project's own
    relative default paths (e.g. WiQAS's Chroma persist directory) resolve
    the same way they do when the target project runs itself.
    """

    timeout_s: float = 120.0

    extra_env: dict[str, str] | None = None
    """Extra environment variables, merged over (not replacing) os.environ.

    Only captured at a worker's first spawn for a given target (see
    worker_pool.WorkerKey) — changing this for an already-running worker
    has no effect until that worker is evicted and respawned.
    """


def run_subprocess_stage(target: SubprocessTarget, payload: dict) -> dict:
    """Run one request against target's persistent worker, spawning it if
    it doesn't exist yet, and return its parsed `data` payload.

    Raises SubprocessLaunchError, SubprocessTimeoutError,
    SubprocessExitError, or SubprocessOutputError on any failure — see
    module docstring for the runner-script contract these correspond to.

    On a worker crash (dies mid-call, or a protocol desync), gets exactly
    one retry against a freshly spawned worker before propagating the
    failure — a crash is assumed to be a one-off (OOM, a transient native
    crash) rather than something retrying makes worse; if the retry also
    fails, that failure is what's raised. A timeout is never retried here
    (see worker_pool.PersistentWorker.call's docstring for why).
    """
    envelope = _call_with_one_crash_retry(target, payload)

    if not envelope.get("ok", False):
        err = envelope.get("error", {})
        raise SubprocessOutputError(
            f"Runner reported failure: {err.get('type', 'Unknown')}: {err.get('message', '')}"
        )

    return envelope["data"]


def _call_with_one_crash_retry(target: SubprocessTarget, payload: dict) -> dict:
    try:
        worker = get_or_create_worker(target)
        return worker.call(payload, timeout_s=target.timeout_s)
    except WorkerCrashedSignal:
        evict(target)

    try:
        worker = get_or_create_worker(target)
        return worker.call(payload, timeout_s=target.timeout_s)
    except WorkerCrashedSignal as e:
        raise SubprocessExitError(
            f"Runner exited with code {e.returncode}: {target.runner_script.name}",
            returncode=e.returncode if e.returncode is not None else -1,
            stdout="",
            stderr=e.stderr_tail,
        ) from e
