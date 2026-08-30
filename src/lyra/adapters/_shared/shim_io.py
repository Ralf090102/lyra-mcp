"""Shared stdlib-only helper for any adapter's runner shim scripts.

Many wrapped projects print their own logging (info/success/warning
messages, progress bars, ...) straight to stdout rather than stderr —
confirmed live for WiQAS (`console = Console()` in its
`src/utilities/utils.py`, a module-level rich.Console with no explicit
`file=`). That's a contract violation for the runner-script boundary (see
lyra.core.subprocess_adapter's module docstring: "stdout carries nothing
but the single JSON envelope"), and it generally can't be fixed on the
wrapped project's own side (read-only adapter — no changes to that
project's repo).

The fix has to work at the OS file-descriptor level, not just by
reassigning `sys.stdout` in Python: a wrapped project's own logging object
(e.g. WiQAS's `console = Console()`) is typically constructed at that
project's own import time, before a runner script gets a chance to
redirect anything, so a plain `contextlib.redirect_stdout` (which only
rebinds the `sys.stdout` name) would not affect an object that already
holds its own reference to the original stdout stream. Duplicating and
swapping the underlying fd (`os.dup2`) redirects every writer that
ultimately flushes through fd 1, regardless of when it grabbed its
reference — this is what makes it work for any wrapped project, not just
WiQAS.

Deliberately project-agnostic and living outside any single adapter's
folder (e.g. `adapters/wiqas/`): runner scripts execute under the *target
project's own* interpreter, not Lyra's, so they can't `import lyra.core...`
— they reach this module via an explicit `sys.path` addition instead (see
any runner script's own import block for the exact path math). Any new
adapter's runner scripts should reuse this the same way rather than
copying it into their own folder.
"""

from __future__ import annotations

import contextlib
import os
import sys
from collections.abc import Iterator


@contextlib.contextmanager
def redirect_fd_stdout_to_stderr() -> Iterator[None]:
    """Redirect the OS-level stdout fd to stderr's target for the `with` block.

    Restores the original stdout fd on exit (including on exception), so
    code after the `with` block can safely print to real stdout again.
    """
    sys.stdout.flush()
    sys.stderr.flush()
    stdout_fd = sys.stdout.fileno()
    saved_fd = os.dup(stdout_fd)
    try:
        os.dup2(sys.stderr.fileno(), stdout_fd)
        yield
    finally:
        sys.stdout.flush()
        os.dup2(saved_fd, stdout_fd)
        os.close(saved_fd)
