"""The `lyra` command: `init` drafts a manifest, `check` proves it on the real target, `serve` runs the MCP server.

What takes long to import is imported inside the commands, where Ctrl+C is already taken care of.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import io
import os
import signal
import sys
import threading
import tomllib
import traceback
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path
from typing import Any

from lyra.errors import InputError, LyraError

OK, FAILED, UNUSABLE = 0, 1, 2  # the exit codes of a command that wasn't interrupted
INTERRUPTED, TERMINATED, UNREAD = 130, 143, 141  # what a shell makes of SIGINT, SIGTERM and SIGPIPE
FINISH_WITHIN_S = 2.0


class _Stopped(Exception):
    """There is no point in going on: the user has interrupted, or nobody reads the output any more."""


def _printable(text: str) -> str:
    """Without half surrogate pairs, which can't be encoded, and without what would steer the terminal."""
    return "".join(c if c.isprintable() or c == "\n" else " " if c.isspace() else "\ufffd" for c in text)


class _Console:
    def __init__(self, debug: bool) -> None:
        self.debug = debug
        self.exit_code: int | None = None  # set once the command has to stop

    def interrupt(self, number: int, frame: object) -> None:
        self.exit_code = TERMINATED if number == signal.SIGTERM else INTERRUPTED

    def go_on(self) -> None:
        if self.exit_code is not None:
            raise _Stopped

    def say(self, text: str = "") -> None:
        self.go_on()
        try:
            print(_printable(text), flush=True)
        except OSError as error:
            if error.errno not in (errno.EPIPE, errno.EINVAL):  # EINVAL: a closed pipe on Windows
                raise
            self.exit_code = UNREAD
            raise _Stopped from None

    def complain(self, error: Exception) -> None:
        self.go_on()
        if isinstance(error, LyraError):
            text = str(error)
        else:
            text = f"unexpected {type(error).__name__}: {error}" + ("" if self.debug else ". --debug shows where")
        with contextlib.suppress(OSError):  # there is nowhere left to say it
            if self.debug:
                traceback.print_exception(error)
            print(_printable(f"lyra: {text}"), file=sys.stderr, flush=True)


def _supervise(console: _Console, work: Callable[[], int], close: Callable[[], None]) -> int:
    """Do the work, then close, both on threads of their own: while the main thread of a Windows process waits for a
    lock, Ctrl+C doesn't reach it."""
    codes: list[int] = []

    def reported() -> None:
        try:
            try:
                codes.append(work())
            except LyraError as error:
                console.complain(error)
                codes.append(UNUSABLE)
            except Exception as error:  # noqa: BLE001 - a bug of Lyra's, or an output that can't be written
                console.complain(error)
                codes.append(FAILED)
        except _Stopped:
            pass

    worker = threading.Thread(target=reported, daemon=True)
    worker.start()
    while worker.is_alive() and console.exit_code is None:
        worker.join(0.1)
    closer = threading.Thread(target=close, daemon=True)
    closer.start()
    while closer.is_alive():
        closer.join(0.1)
    worker.join(FINISH_WITHIN_S)  # so that no file is left half written
    if console.exit_code is not None:
        os._exit(console.exit_code)  # a normal end would flush a closed stdout, or wait for what still runs
    return codes[0]


def _write(path: Path, data: bytes) -> None:
    """Whole or not at all."""
    part = path.with_name(f"{path.name}.tmp")
    try:
        with part.open("wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(part, path)
    except OSError:
        part.unlink(missing_ok=True)
        raise


def _init(args: argparse.Namespace, console: _Console) -> int:
    from lyra.manifest import lyra_home
    from lyra.scan import draft

    drafted = draft(args.repo, args.name, args.python)
    told = tomllib.loads(drafted.manifest)
    name = told["name"]
    path = (args.home or lyra_home()) / "projects" / f"{name}.toml"
    old = path.with_name(f"{path.name}.bak") if path.exists() else None
    if old and not args.force:
        raise InputError(f"{path} exists already. --force replaces it, and keeps it as {old.name}")
    console.go_on()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if old:
            _write(old, path.read_bytes())
        _write(path, drafted.manifest.encode("utf-8"))
    except OSError as error:
        raise LyraError(f"{path} can't be written: {error}") from error

    console.say(f"Wrote {path}")
    if old:
        console.say(f"The one before it is {old}")
    active = [kind for kind in drafted.candidates if kind in told.get("stages", {})]
    if active:
        console.say("\nStages, chosen by their names and parameters:")
    for kind in active:
        best, *others = drafted.candidates[kind]
        more = f"; {len(others)} more in the manifest" if others else ""
        console.say(f"  {kind}: {best.call} ({best.file}:{best.line}){more}")
    if drafted.notes:
        console.say("\nTo look at:")
    for note in drafted.notes:
        console.say(f"  - {note}")
    command = f"lyra check {name}" + (f' --home "{args.home}"' if args.home else "")
    console.say("\nNext:")
    if not active:
        console.say("  - No stage is active, so the manifest needs a hook before `lyra check` can load it")
    console.say("  - Under [check], set `query` to a question that the data can answer")
    console.say(f"  - {command}")
    return OK


def _folder(text: str) -> Path:
    return Path(os.path.abspath(os.path.expanduser(text)))


def _parser() -> argparse.ArgumentParser:
    plain: dict[str, Any] = {"color": False} if sys.version_info >= (3, 14) else {}
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--home", type=_folder, help="the folder with Lyra's projects (else LYRA_HOME, else ~/.lyra)")
    common.add_argument("--debug", action="store_true", help="show Python's traceback with an error")

    parser = argparse.ArgumentParser(prog="lyra", description="Runs the stages of any RAG pipeline.", **plain)
    parser.add_argument("--version", action="version", version=f"lyra {version('lyra-mcp')}")
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")

    init = commands.add_parser("init", parents=[common], help="draft the manifest of a repo, without running its code")
    init.add_argument("repo", help="the folder that the target's own imports start from")
    init.add_argument("--name", help="of the project (default: the folder's)")
    init.add_argument("--python", help="the target's interpreter (default: the one in the repo's .venv)")
    init.add_argument("--force", action="store_true", help="replace a manifest that exists, and keep it as .bak")

    commands.add_parser("check", parents=[common], help="run the stages of a project once, and record what was seen")
    commands.add_parser("serve", parents=[common], help="run the MCP server over stdin and stdout")
    return parser


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):  # there may be none
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    args = _parser().parse_args()
    console = _Console(args.debug)
    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), console.interrupt)
    return _supervise(console, lambda: _init(args, console), lambda: None)
