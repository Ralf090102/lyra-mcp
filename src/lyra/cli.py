"""The `lyra` command: `init` drafts a manifest, `check` proves it on the real target, `serve` runs the MCP server.

What takes long to import is imported where it is used: by then Ctrl+C is taken care of.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import io
import json
import os
import re
import signal
import sys
import textwrap
import threading
from collections import Counter
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from lyra.errors import InputError, LyraError, ManifestError, NotFoundError, StageFailed

if TYPE_CHECKING:
    from lyra.engine import Engine, StageRun
    from lyra.manifest import Manifest, Stage

OK, FAILED, UNUSABLE = 0, 1, 2  # the exit codes of a command that wasn't interrupted
INTERRUPTED, TERMINATED, UNREAD = 130, 143, 141  # what a shell makes of SIGINT, SIGTERM and SIGPIPE
FINISH_WITHIN_S = 2.0
SHOWN = 80  # characters of a text in the output of `lyra check`
NOTHING = {
    "retrieve": "the check query found nothing; choose one your data answers",
    "rerank": "it kept none of the documents it was given, so the shape of its result can't be seen",
}
# The kind of stage whose result is an input of others.
SUPPLIERS = {"documents": "retrieve", "answer": "generate"}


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

    def leave(self) -> None:
        """Ends the process if it has to stop. A normal end would flush a closed stdout and wait for every thread."""
        if self.exit_code is not None:
            os._exit(self.exit_code)

    def say(self, text: str = "") -> None:
        self.go_on()
        try:
            print(_printable(text), flush=True)
        except OSError as error:
            closed = error.errno in (errno.EPIPE, errno.EINVAL)  # EINVAL: a closed pipe on Windows
            if not closed:
                self.complain(LyraError(f"the output can't be written: {error}"))
            self.exit_code = UNREAD if closed else FAILED
            raise _Stopped from None

    def complain(self, error: BaseException) -> None:
        self.go_on()
        if isinstance(error, LyraError):
            text = str(error)
        else:
            text = f"unexpected {type(error).__name__}: {error}" + ("" if self.debug else ". --debug shows where")
        with contextlib.suppress(OSError):  # there is nowhere left to say it
            if self.debug:
                import traceback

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
            except Exception as error:  # noqa: BLE001 - a bug of Lyra's, told like every error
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
    console.leave()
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


def _unused(path: Path) -> Path:
    """`<name>.bak`, or with a number: an earlier copy may be the only one with the user's own edits."""
    names = (path.with_name(f"{path.name}.bak{number}") for number in ("", *range(2, 1000)))
    return next(name for name in names if not name.exists())


def _init(args: argparse.Namespace, console: _Console) -> int:
    import tomllib

    from lyra.manifest import lyra_home
    from lyra.scan import draft

    drafted = draft(args.repo, args.name, args.python)
    told = tomllib.loads(drafted.manifest)
    name = told["name"]
    path = (args.home or lyra_home()) / "projects" / f"{name}.toml"
    old = _unused(path) if path.exists() else None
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
        console.say(f"Kept the old one as {old}")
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


def _supplier(manifest: Manifest, stage: Stage, canonical: str) -> str | None:
    """The stage whose result is this input: the last one that a pipeline has before it, else the first in the file."""
    kind = SUPPLIERS.get(canonical)
    for pipeline in manifest.pipelines.values():
        if stage.name in pipeline.steps:
            for step in reversed(pipeline.steps[: pipeline.steps.index(stage.name)]):
                if manifest.stages[step].kind == kind:
                    return step
    return next((other.name for other in manifest.stages.values() if other.kind == kind), None)


def _needs(manifest: Manifest, name: str) -> set[str]:
    """The stages that have to run before this one."""
    stage = manifest.stages[name]
    direct = {supplier for canonical in stage.input if (supplier := _supplier(manifest, stage, canonical))}
    return direct.union(*(_needs(manifest, supplier) for supplier in direct))


def _why(error: LyraError, debug: bool) -> str:
    """The error's text, without a traceback in which no line is the target's, as after a typo in `call`."""
    if isinstance(error, StageFailed) and not debug:
        files = re.findall(r'File "(.+?)", line \d', error.detail)
        others = ("<frozen importlib", str(Path(__file__).parent))  # Python's import and Lyra itself
        if files and all(file.startswith(others) or Path(file).parent.name == "importlib" for file in files):
            return str(StageFailed(error.phase, error.type, error.message))
    return str(error)


def _short(text: str) -> str:
    return " ".join(text.split())[:SHOWN]


def _seen(run: StageRun) -> Iterator[str]:
    """What a person needs to tell whether the right fields were read."""
    output = run.output
    yield f"ok in {output.seconds:.2f} s"
    if output.answer is not None:
        yield f"answer: {_short(output.answer)}"
    if output.scores is not None:
        yield "scores: " + ", ".join(f"{name} = {score}" for name, score in output.scores.items())
    if output.documents is not None:
        yield f"documents: {len(output.documents)}"
    if output.documents:
        first = output.documents[0]
        score = "no score" if first.score is None else f"score {first.score:.4g}"
        yield f"the first: id {_short(first.id)}, {score}, {_short(first.content)}"
    found = output.mapping.model_dump(exclude_none=True)
    yield "mapping: " + ", ".join(f"{field} = {json.dumps(path, ensure_ascii=False)}" for field, path in found.items())
    yield from (f"warning: {warning}" for warning in output.warnings)


class _Check:
    """`lyra check` for one project. Its methods return how each stage went: "ok", "failed" or "skipped"."""

    def __init__(self, engine: Engine, manifest: Manifest, console: _Console) -> None:
        self.engine, self.manifest, self.console = engine, manifest, console
        self.runs: dict[str, StageRun] = {}  # those that worked, by stage

    def stages(self, wanted: list[Stage]) -> list[str]:
        """Runs these stages, and first those that supply them, which are neither recorded nor counted."""
        from lyra.scan import KINDS

        names = {stage.name for stage in wanted}
        needed = names.union(*(_needs(self.manifest, name) for name in names))
        results = []
        for stage in sorted(self.manifest.stages.values(), key=lambda stage: KINDS.index(stage.kind)):
            if stage.name in needed:
                result = self.run(stage, record=stage.name in names)
                if stage.name in names or result == "failed":
                    results.append(result)
        return results

    def run(self, stage: Stage, record: bool) -> str:
        self.title(stage, "" if record else ", only for its result")
        given, documents_from, missing = self.input(stage)
        if missing:
            return self.end("skipped", f"there is nothing to give it as {' or '.join(missing)}")
        project = self.manifest.name
        try:
            before = self.engine.describe(project, stage.name, live=True).description
            run = self.engine.run_stage(project, stage.name, given, documents_from=documents_from, use_lock=False)
            if stage.kind in NOTHING and not run.output.documents:
                return self.end("failed", NOTHING[stage.kind])
            if record:
                # An edit meanwhile: the lock would get the parameters of one version and the result of another.
                if self.engine.describe(project, stage.name, live=True).description != before:
                    return self.end("failed", "its parameters changed during the check, so nothing was recorded")
                self.engine.record_check(project, stage.name, before, run)
        except LyraError as error:
            return self.end("failed", _why(error, self.console.debug))
        self.runs[stage.name] = run
        for line in _seen(run):
            self.console.say(f"  {line}")
        return "ok"

    def input(self, stage: Stage) -> tuple[dict[str, Any], str | None, list[str]]:
        """The input, the run that its documents come from, and what is missing."""
        given: dict[str, Any] = {}
        documents_from, missing = None, []
        for canonical in stage.input:
            supplier = _supplier(self.manifest, stage, canonical)
            run = self.runs.get(supplier) if supplier else None
            own = getattr(self.manifest.check, canonical)
            if run and canonical == "documents":
                documents_from = run.run_id
            elif run:
                given[canonical] = run.output.answer
            elif own and canonical == "documents":
                given[canonical] = [{"id": f"check-{n}", "content": text} for n, text in enumerate(own, 1)]
            elif own:
                given[canonical] = own
            else:
                reason = "[check] has none"
                missing.append(f"`{canonical}` ({f'{supplier} gave none, and {reason}' if supplier else reason})")
        return given, documents_from, missing

    def signature(self, stage: Stage) -> str:
        """Compares it with the lock. The target is imported and built, but not called."""
        self.title(stage)
        if stage.url:
            return self.end("skipped", "a service doesn't say what it takes")
        try:
            view = self.engine.describe(self.manifest.name, stage.name, live=True)
            changes = self.engine.compare(self.manifest.name, stage.name, view.description)
        except LyraError as error:
            return self.end("failed", _why(error, self.console.debug))
        if changes:
            return self.end("failed", "\n".join(changes))
        since = ", though the manifest or its hooks have changed since" if view.status == "stale" else ""
        self.console.say(f"  ok, as in the last check{since}")
        return "ok"

    def title(self, stage: Stage, more: str = "") -> None:
        self.console.say(f"{self.manifest.name}.{stage.name}{more}")

    def end(self, result: str, why: str) -> str:
        self.console.say(textwrap.indent(f"{result.upper()}: {why}", "  "))
        return result


def _check(engine: Engine, args: argparse.Namespace, console: _Console) -> int:
    from lyra.scan import PLACEHOLDER_QUERY

    projects = {project.name: project for project in engine.projects()}
    if not projects:
        raise InputError(f"there is no project in {engine.home / 'projects'}. `lyra init <repo>` drafts one")
    for name in args.project:
        if name not in projects:
            raise NotFoundError("project", name, projects)
    chosen = [projects[name] for name in dict.fromkeys(args.project) or projects]
    stages = dict.fromkeys(
        stage for project in chosen for stage in (project.manifest.stages if project.manifest else ())
    )
    if args.stage and args.stage not in stages and all(project.manifest for project in chosen):
        raise NotFoundError("stage", args.stage, stages)

    results: list[str] = []
    for project in chosen:
        manifest = project.manifest
        if manifest is None:
            console.complain(ManifestError(project.problems))
            results.append("unusable")
            continue
        for note in manifest.notes + project.warnings:
            console.say(f"{project.name}: {note}")
        check = _Check(engine, manifest, console)
        wanted = [stage for stage in manifest.stages.values() if args.stage in (None, stage.name)]
        if not wanted:
            console.say(f"{project.name}: it has no stage {args.stage!r}")
        elif args.signatures:
            results += [check.signature(stage) for stage in wanted]
        elif manifest.check.query == PLACEHOLDER_QUERY:
            problem = "`query` under [check] is still the placeholder. Put a question there that the data can answer"
            console.complain(ManifestError([f"{manifest.path}: {problem}"]))
            results.append("unusable")
        else:
            results += check.stages(wanted)
        with contextlib.suppress(NotFoundError):  # its manifest was removed meanwhile, and that has ended the worker
            engine.stop(project.name)  # so that its models are gone before the next project loads its own
    console.say("\n" + ", ".join(f"{count} {result}" for result, count in Counter(results).items()))
    return UNUSABLE if "unusable" in results else FAILED if "failed" in results else OK


def _serve(args: argparse.Namespace, console: _Console) -> int:
    """Runs on the main thread, as under the name `lyra-mcp`: only there can Ctrl+C cancel the session, whose end stops
    the workers."""
    # The thread that reads stdin can't be cancelled, so the process would stay until the client sends something.
    guard = threading.Timer(FINISH_WITHIN_S, console.leave)
    guard.daemon = True

    def interrupt(number: int, frame: object) -> None:
        console.leave()  # asked twice
        console.interrupt(number, frame)
        guard.start()
        raise KeyboardInterrupt

    try:
        _on_interrupt(interrupt)
        from lyra.server import main as serve

        serve(args.home)
    except (Exception, KeyboardInterrupt, BaseExceptionGroup) as error:  # noqa: BLE001 - told like every error
        console.leave()
        console.complain(error)
        return FAILED
    console.leave()
    return OK


def _folder(text: str) -> Path:
    return Path(os.path.abspath(os.path.expanduser(text)))


class _Version(argparse.Action):
    def __call__(self, parser: argparse.ArgumentParser, *rest: object) -> None:
        from importlib.metadata import version

        print("lyra", version("lyra-mcp"))
        parser.exit()


def _parser() -> argparse.ArgumentParser:
    plain: dict[str, Any] = {"color": False} if sys.version_info >= (3, 14) else {}
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--home", type=_folder, help="the folder with Lyra's projects (else LYRA_HOME, else ~/.lyra)")
    common.add_argument("--debug", action="store_true", help="show Python's traceback with an error")

    parser = argparse.ArgumentParser(prog="lyra", description="Runs the stages of any RAG pipeline.", **plain)
    parser.add_argument("--version", action=_Version, nargs=0, help="show Lyra's version")
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")

    init = commands.add_parser("init", parents=[common], help="draft the manifest of a repo, without running its code")
    init.add_argument("repo", help="the folder that the target's own imports start from")
    init.add_argument("--name", help="of the project (default: the folder's)")
    init.add_argument("--python", help="the target's interpreter (default: the one in the repo's .venv)")
    init.add_argument("--force", action="store_true", help="replace a manifest that exists, and keep it as .bak")

    check = commands.add_parser("check", parents=[common], help="run each stage once, and record what was seen")
    check.add_argument("project", nargs="*", help="the projects to check (default: all)")
    check.add_argument("--stage", help="check only this one; those that supply it are run too, but not recorded")
    signatures = "only compare the functions' parameters with the last check, and call nothing"
    check.add_argument("--signatures", action="store_true", help=signatures)
    commands.add_parser("serve", parents=[common], help="run the MCP server over stdin and stdout")
    return parser


def _on_interrupt(handler: Callable[[int, Any], None]) -> None:
    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), handler)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):  # there may be none
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    args = _parser().parse_args()
    console = _Console(args.debug)
    if args.command == "serve":
        return _serve(args, console)
    _on_interrupt(console.interrupt)
    if args.command == "init":
        return _supervise(console, lambda: _init(args, console), lambda: None)
    from lyra.engine import Engine

    engine = Engine(args.home)
    return _supervise(console, lambda: _check(engine, args, console), engine.close)
