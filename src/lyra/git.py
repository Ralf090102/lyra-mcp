"""The git program, which has to be the user's own."""

from __future__ import annotations

import os
from pathlib import Path


def find_git(root: Path) -> str | None:
    """git by its absolute path, never one from the current folder or from the repo in `root`.

    Left to the system, Windows looks in the current folder first, and so does an empty entry of PATH elsewhere.
    """
    program = "git.exe" if os.name == "nt" else "git"
    inside, current = root.resolve(), Path.cwd().resolve()
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        path = Path(entry.strip('"')) / program
        if not path.is_absolute() or not os.path.isfile(path) or not os.access(path, os.X_OK):
            continue
        real = path.resolve()
        if current in (path.parent.resolve(), real.parent):
            continue
        if not (path.is_relative_to(root) or real.is_relative_to(inside)):
            return str(path)
    return None
