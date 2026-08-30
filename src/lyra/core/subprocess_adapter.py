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
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from lyra.core.errors import (
    SubprocessExitError,
    SubprocessLaunchError,
    SubprocessOutputError,
    SubprocessTimeoutError,
)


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
    """Extra environment variables, merged over (not replacing) os.environ."""


def run_subprocess_stage(target: SubprocessTarget, payload: dict) -> dict:
    """Run a runner shim script and return its parsed `data` payload.

    Raises SubprocessLaunchError, SubprocessTimeoutError,
    SubprocessExitError, or SubprocessOutputError on any failure — see
    module docstring for the runner-script contract these correspond to.
    """
    if not target.interpreter.exists():
        raise SubprocessLaunchError(f"Interpreter not found: {target.interpreter}")
    if not target.runner_script.exists():
        raise SubprocessLaunchError(f"Runner script not found: {target.runner_script}")

    # Force UTF-8 stdio in the subprocess. On Windows, a process whose
    # stdout/stderr aren't attached to a real console (piped, or
    # redirected to a file) falls back to the system codepage (e.g.
    # cp1252), not UTF-8 — confirmed live: WiQAS's own logging (emoji,
    # non-ASCII content) threw UnicodeEncodeError under exactly this
    # setup. This is a universal risk for any wrapped project's
    # subprocess, not WiQAS-specific, so it's a default here rather than
    # a per-adapter patch. `extra_env` can still override it if a caller
    # ever needs to.
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", **(target.extra_env or {})}

    try:
        proc = subprocess.run(  # noqa: S603 - interpreter/script are config-supplied, not user input
            [str(target.interpreter), str(target.runner_script)],
            input=json.dumps(payload),
            capture_output=True,
            # Explicit encoding, not bare text=True: PYTHONIOENCODING above
            # only controls how the *child* encodes its output bytes. The
            # *parent*'s own decode of those captured bytes still falls
            # back to the parent's locale-preferred encoding (cp1252 here)
            # unless told otherwise — confirmed live: a bare text=True
            # crashed with UnicodeDecodeError reading real UTF-8 output
            # from WiQAS. errors="replace" on top since stderr is only
            # used for diagnostics, not structurally parsed — it shouldn't
            # be able to crash the adapter on its own.
            encoding="utf-8",
            errors="replace",
            cwd=str(target.cwd),
            env=env,
            timeout=target.timeout_s,
        )
    except FileNotFoundError as e:
        raise SubprocessLaunchError(str(e)) from e
    except subprocess.TimeoutExpired as e:
        raise SubprocessTimeoutError(
            f"Stage subprocess exceeded {target.timeout_s}s: {target.runner_script.name}"
        ) from e

    if proc.returncode != 0:
        raise SubprocessExitError(
            f"Runner exited with code {proc.returncode}: {target.runner_script.name}",
            returncode=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
        )

    try:
        envelope = json.loads(proc.stdout)
    except json.JSONDecodeError as e:
        raise SubprocessOutputError(
            f"Runner stdout was not valid JSON: {e}\nstdout={proc.stdout!r}\nstderr={proc.stderr!r}"
        ) from e

    if not envelope.get("ok", False):
        err = envelope.get("error", {})
        raise SubprocessOutputError(
            f"Runner reported failure: {err.get('type', 'Unknown')}: {err.get('message', '')}"
        )

    return envelope["data"]
