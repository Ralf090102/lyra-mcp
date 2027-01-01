"""What `lyra check` last saw of each stage: `<home>/locks/<project>.json`. It holds no document text and no query."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, ValidationError

from lyra.errors import LyraError
from lyra.git import ask_git
from lyra.manifest import Stage
from lyra.models import Mapping, Param, StageDescription

LockStatus = Literal["unchecked", "stale", "checked"]


class Sample(BaseModel):
    seconds: float
    documents: int | None = None


class StageLock(BaseModel):
    checked_at: datetime
    target_commit: str | None = None
    definition: str
    args: dict[str, Any]  # what the check passed; not part of the definition
    params: list[Param]
    accepts_extra: bool
    doc: str | None = None  # Lyra 0.2 wrote none
    mapping: Mapping
    sample: Sample


class _File(BaseModel):
    schema_: Annotated[Literal[1], Field(alias="schema")]
    stages: dict[str, StageLock]


def patiently[T](action: Callable[[], T], seconds: float) -> T:
    """Windows refuses to open or replace a file while another process has it open or is replacing it."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            return action()
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.02)


def replace_file(path: Path, data: bytes) -> None:
    """Write a file that other processes always see whole, the old one or the new one. Raises OSError.

    A link stays one, and the file it leads to keeps its mode.
    """
    path = path.resolve() if path.is_symlink() else path
    path.parent.mkdir(parents=True, exist_ok=True)
    file = tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.stem, suffix=".tmp", delete=False)
    try:
        with file:
            file.write(data)
        with contextlib.suppress(FileNotFoundError):  # it is a new file
            shutil.copymode(path, file.name)
        patiently(lambda: os.replace(file.name, path), 2.0)
    except OSError:
        with contextlib.suppress(OSError):  # the first error says more
            os.chmod(file.name, 0o600)  # Windows deletes no file that may only be read
            patiently(lambda: os.unlink(file.name), 0.3)
        raise


class HeldError(Exception):
    pass


@contextmanager
def held(path: Path, seconds: float) -> Iterator[None]:
    """Hold this file, which nobody else can do meanwhile, not even in this process. HeldError if somebody still does
    after so many seconds. The system lets go of it when the process ends, however it ends."""
    with path.open("ab") as file:
        deadline = time.monotonic() + seconds
        while not _grab(file.fileno()):
            if time.monotonic() >= deadline:
                raise HeldError(path)
            time.sleep(0.02)  # after a kill, Windows takes a moment to let go
        try:
            yield
        finally:
            _let_go(file.fileno())


if sys.platform == "win32":
    import msvcrt

    def _grab(file: int) -> bool:
        os.lseek(file, 0, os.SEEK_SET)
        try:
            msvcrt.locking(file, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def _let_go(file: int) -> None:
        os.lseek(file, 0, os.SEEK_SET)
        msvcrt.locking(file, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _grab(file: int) -> bool:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    def _let_go(file: int) -> None:
        fcntl.flock(file, fcntl.LOCK_UN)


def read_lock(path: Path) -> dict[str, StageLock]:
    """The entries by stage; none without a file. OSError: it can't be read. ValueError: it makes no sense."""
    try:
        text = patiently(path.read_bytes, 0.3)
    except FileNotFoundError:
        return {}
    try:
        return _File.model_validate_json(text).stages
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(map(str, first["loc"]))
        raise ValueError(f"{where}: {first['msg']}" if where else first["msg"]) from error


def write_entry(path: Path, stage: str, entry: StageLock) -> None:
    """Put one stage's entry into the file, which other processes always see whole.

    When two processes write entries of one project at the same moment, the last one wins and the other's is lost.
    """
    try:
        try:
            entries = read_lock(path)
        except ValueError:
            entries = {}  # nothing in it can be kept
        stages = {name: seen.model_dump(mode="json") for name, seen in {**entries, stage: entry}.items()}
        replace_file(path, json.dumps({"schema": 1, "stages": stages}, indent=2, ensure_ascii=False).encode("utf-8"))
    except OSError as error:
        raise LyraError(f"the lock {path} can't be written: {error}") from error


def definition(stage: Stage, hooks: bytes) -> str:
    """Changes when what the check proved may no longer hold: the target, or how its input and output are read."""
    what = stage.model_dump(include={"kind", "call", "url", "input", "output"})
    digest = hashlib.sha256(json.dumps(what, sort_keys=True).encode("utf-8"))
    if stage.uses_hooks:
        digest.update(hooks)
    return digest.hexdigest()[:16]


def differences(entry: StageLock, live: StageDescription) -> list[str]:
    """How the target's signature differs from the locked one, one line per parameter. A docstring isn't part of it."""
    before = {param.name: param for param in entry.params}
    now = {param.name: param for param in live.params}
    lines = [f"`{name}` is gone" for name in before if name not in now]
    for name, param in now.items():
        old = before.get(name)
        if old is None:
            lines.append(f"`{name}` is new{' and required' if param.required else ''}")
            continue
        changes = []
        if old.required != param.required:
            changes.append("is now required" if param.required else "is no longer required")
        elif old.default != param.default:
            changes.append(f"has default {param.default!r}, was {old.default!r}")
        if old.type != param.type:
            changes.append(f"has type {param.type}, was {old.type}")
        if changes:
            lines.append(f"`{name}` {' and '.join(changes)}")
    if entry.accepts_extra != live.accepts_extra:
        lines.append(f"it {'now takes' if live.accepts_extra else 'no longer takes'} arguments under any name")
    return lines


def target_commit(root: Path | None) -> str | None:
    """The short commit a target is at, or None when git can't tell."""
    commit = ask_git(root, "rev-parse", "--short", "--verify", "HEAD") if root else None
    return None if commit is None else commit.decode().strip()
