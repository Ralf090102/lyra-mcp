"""The git program, which has to be the user's own, and what it says about a target's code."""

from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path

LARGE = 1_000_000  # bytes; an untracked file of that size is data
SLOW_S = 30  # git reads every file of a large repo when nothing is cached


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


def ask_git(root: Path, *command: str, within: float = 10) -> bytes | None:
    """What git prints for this folder, or None if there is no git or it says no."""
    git = find_git(root)
    if git is None:
        return None
    environment = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    try:
        done = subprocess.run(
            [git, "-C", str(root), *command],
            env=environment,  # inside a git hook, GIT_DIR would point at another repo
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=within,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def uncommitted(root: Path, besides: Path) -> dict[str, str] | None:
    """What differs from the commit in the whole repo of `root`: a hash of each such file, by its path in the repo.

    Untracked files count too, as code that isn't added yet, but for those that are large, that git ignores, that Python
    writes itself, or that lie in the folder `besides`. None if git can't tell.
    """
    top = ask_git(root, "rev-parse", "--show-toplevel")
    # The repo's own settings may name a program for the first, and the second keeps git from writing its index.
    quiet = ("-c", "core.fsmonitor=false", "--no-optional-locks")
    listed = ask_git(
        root, *quiet, "status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all", within=SLOW_S
    )
    if top is None or listed is None:
        return None
    folder = Path(os.fsdecode(top.rstrip(b"\r\n")))
    files: dict[str, str] = {}
    for entry in filter(None, listed.split(b"\0")):
        name, new = os.fsdecode(entry[3:]), entry.startswith(b"??")
        path = folder / name
        if path.is_relative_to(besides) or (new and "__pycache__" in path.parts):
            continue
        if path.is_dir() and not path.is_symlink():  # a submodule, or a repo of its own that nobody has added
            broken = ask_git(path, "rev-parse", "--show-toplevel") == top  # then git takes it for a part of this one
            inside = None if broken else (ask_git(path, "rev-parse", "HEAD"), uncommitted(path, besides))
            files[name.rstrip("/")] = hashlib.sha256(repr(inside).encode()).hexdigest()[:16]
        elif not (new and _size(path) >= LARGE):
            files[name] = _digest(path)
    return files


def _size(path: Path) -> int:
    try:
        return path.lstat().st_size
    except OSError:
        return 0


def _digest(path: Path) -> str:
    try:
        if path.is_symlink():
            return f"a link to {os.readlink(path)}"
        with path.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest()[:16]
    except OSError:  # deleted, or not to be read
        return "not there"
