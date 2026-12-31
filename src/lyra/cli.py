"""The `lyra` command: `init` drafts a manifest, `check` proves it on the real target, `compare` measures it with the
project's own questions, and `serve` runs the MCP server.

What takes long to import is imported where it is used: by then Ctrl+C is taken care of.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import io
import json
import os
import signal
import sys
import textwrap
import threading
from collections import Counter
from collections.abc import Callable, Collection, Iterator
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from lyra.errors import (
    ContractError,
    InputError,
    LyraError,
    ManifestError,
    NotFoundError,
    ShapeError,
    StageFailed,
    StageTimeout,
    WorkerError,
)

if TYPE_CHECKING:
    from lyra.answers import Run
    from lyra.engine import Engine, StageRun
    from lyra.manifest import Manifest, Stage
    from lyra.measure import Case, Comparison, Row

OK, FAILED, UNUSABLE = 0, 1, 2  # the exit codes of a command that wasn't interrupted
INTERRUPTED, TERMINATED, UNREAD = 130, 143, 141  # what a shell makes of SIGINT, SIGTERM and SIGPIPE
FINISH_WITHIN_S = 2.0
SHOWN = 80  # characters of a text in the output
GIVEN_SHOWN = 200  # of what a model was given, enough to see how it starts and how the first two texts are joined
LISTED = 20  # questions in one list
WIDTH = 80  # of a terminal, for the table
NOTHING = {
    "retrieve": "the check query found nothing; choose one your data answers",
    "rerank": "it kept none of the documents it was given, so the shape of its result can't be seen",
}
EXAMPLE = """schema = 1

[[questions]]
query = "Why would a cat bite me?"
expect = ["words from the passage that answers it"]

[[questions]]
query = "What does a cat cost per month?"
expect = []  # nothing in the data answers it
"""
KEPT = (
    "Answers, and the texts of your documents that the model was given for them, are kept on this computer, in "
    "~/.lyra/answers/<project>, until a newer comparison is complete."
)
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

    def warn(self, text: str) -> None:
        self.go_on()
        self._mention(text)

    def last_words(self, text: str) -> None:
        """Say this if the user has interrupted the command, and end the work then."""
        if self.exit_code in (INTERRUPTED, TERMINATED):
            self._mention(text)
        self.go_on()

    def _mention(self, text: str) -> None:
        with contextlib.suppress(OSError):
            print(f"lyra: {text}", file=sys.stderr, flush=True)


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


def _short(text: str, characters: int = SHOWN) -> str:
    return " ".join(text.split())[:characters]


def _seen(run: StageRun) -> Iterator[str]:
    """What a person needs to tell whether the right fields were read."""
    output = run.output
    yield f"ok in {output.seconds:.2f} s"
    if output.answer is not None:
        yield f"answer: {_short(output.answer)}"
    if output.given is not None:
        texts = f"{len(output.given)} text{'s' * (len(output.given) != 1)}"
        yield f"given: {texts}: {_short(' '.join(output.given), GIVEN_SHOWN)}" if output.given else "given: nothing"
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
        given, missing = self.input(stage)
        if missing:
            return self.end("skipped", f"there is nothing to give it as {' or '.join(missing)}")
        project = self.manifest.name
        try:
            seen = self.engine.describe(project, stage.name, live=True)
            run = self.engine.run_stage(project, stage.name, given, use_lock=False)
            if stage.kind in NOTHING and not run.output.documents:
                return self.end("failed", NOTHING[stage.kind])
            if record:
                # The lock would get the parameters of one version and the result of another.
                if seen.definition != run.definition:
                    return self.end("failed", "it was edited during the check, so nothing was recorded")
                self.engine.record_check(project, stage.name, seen.description, run)
        except LyraError as error:
            return self.end("failed", str(error))
        self.runs[stage.name] = run
        for line in _seen(run):
            self.console.say(f"  {line}")
        return "ok"

    def input(self, stage: Stage) -> tuple[dict[str, Any], list[str]]:
        """The input and what is missing."""
        given: dict[str, Any] = {}
        missing = []
        for canonical in stage.input:
            supplier = _supplier(self.manifest, stage, canonical)
            run = self.runs.get(supplier) if supplier else None
            own = getattr(self.manifest.check, canonical)
            if run and canonical == "documents":
                given[canonical] = [document.model_dump() for document in run.output.documents or []]
            elif run:
                given[canonical] = run.output.answer
            elif own and canonical == "documents":
                given[canonical] = [{"id": f"check-{n}", "content": text} for n, text in enumerate(own, 1)]
            elif own:
                given[canonical] = own
            else:
                reason = "[check] has none"
                missing.append(f"`{canonical}` ({f'{supplier} gave none, and {reason}' if supplier else reason})")
        return given, missing

    def signature(self, stage: Stage) -> str:
        """Compares it with the lock. The target is imported and built, but not called."""
        self.title(stage)
        if stage.url:
            return self.end("skipped", "a service doesn't say what it takes")
        try:
            view = self.engine.describe(self.manifest.name, stage.name, live=True)
            changes = self.engine.compare(self.manifest.name, stage.name, view.description)
        except LyraError as error:
            return self.end("failed", str(error))
        if changes is None:
            return self.end("skipped", "it has never been checked, so there is nothing to compare with")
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
    from lyra.questions import QuestionError, questions_path, read_questions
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
    if args.stage is not None and args.stage not in stages and all(project.manifest for project in chosen):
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
        try:
            questions = read_questions(questions_path(engine.home, project.name))
        except QuestionError as error:
            console.say(f"{project.name}'s questions\n" + textwrap.indent(f"FAILED: {error}", "  "))
            results.append("failed")
        else:
            without = sum(not question.answerable for question in questions)
            if questions:
                console.say(f"{project.name}: {len(questions)} questions, {without} of them without an answer")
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


class _Progress:
    """One line that is rewritten, for a person at a terminal."""

    def __init__(self) -> None:
        self.width = 0
        self.there: dict[str, int] = {}  # by row, how many answers it had when it began
        self.shown = sys.stderr is not None and sys.stderr.isatty()

    def __call__(self, row: str, done: int, total: int) -> None:
        there = self.there.setdefault(row, done - 1)
        self.show(f"{row} {done} of {total}" + (f", {there} were there already" if there and done < total else ""))

    def show(self, text: str) -> None:
        if self.shown:
            with contextlib.suppress(OSError):
                print(f"\r{text.ljust(self.width)}", end="" if text else "\r", file=sys.stderr, flush=True)
            self.width = len(text)


def _manifest(engine: Engine, name: str) -> Manifest:
    projects = {project.name: project for project in engine.projects()}
    if name not in projects:
        raise NotFoundError("project", name, projects)
    manifest = projects[name].manifest
    if manifest is None:
        raise ManifestError(projects[name].problems)
    return manifest


def _compare(engine: Engine, args: argparse.Namespace, console: _Console) -> int:
    from lyra.measure import measure
    from lyra.questions import questions_path, read_questions
    from lyra.results import load, may_save, save

    if args.replace and not args.save:
        raise InputError("--replace goes with --save")
    if args.allow_lost is not None and not args.against:
        raise InputError("--allow-lost goes with --against")
    name, home = args.project, engine.home
    manifest = _manifest(engine, name)
    for variant in args.variants:
        if variant not in manifest.variants:
            raise NotFoundError("variant", variant, manifest.variants)
    path = questions_path(home, name)
    questions = read_questions(path)
    if not questions:
        raise InputError(f"{name} has no questions yet. Write some to {path}, in this form:\n\n{EXAMPLE}")
    if args.save:
        may_save(home, name, args.save, args.replace, args.against)
    before = load(home, name, args.against) if args.against else None

    variants = {variant: manifest.variants[variant] for variant in args.variants}
    progress = _Progress()
    progress.show(f"{name}: loading")
    try:
        done = measure(
            engine,
            name,
            args.pipeline,
            variants,
            questions,
            before=before,
            save_as=args.save,
            runs=args.runs,
            fresh=args.fresh,
            progress=progress,
        )
    except (ContractError, ShapeError, StageFailed, StageTimeout, WorkerError) as error:  # it was run, and it failed
        progress.show("")
        console.complain(error)
        return FAILED
    finally:
        progress.show("")
    if done.run and done.run.asked:
        again = "the same command without --fresh" if args.fresh else "the same command"
        console.last_words(f"{done.run.asked} of {done.run.of} answers are there, and {again} goes on from there")
    code = _told(done, args, console, missed=not variants)
    if args.save:
        try:
            save(home, name, args.save, done, args.replace)
        except LyraError as error:
            console.complain(error)
            return FAILED
        if not args.json:
            console.say(f"\nSaved as {args.save}")
    return code


def _answers(engine: Engine, args: argparse.Namespace, console: _Console) -> int:
    """What `compare` shows of a run that is complete, without asking anything."""
    from lyra.answers import newest_complete, read_run, when
    from lyra.judging import open_judging
    from lyra.measure import show
    from lyra.questions import questions_path, read_questions
    from lyra.results import load

    name, home, above = args.project, engine.home, []
    manifest = _manifest(engine, name)

    def far(run: Run) -> str:
        done, of = run.there
        return f"isn't complete: it has {done} of {of} answers. The same `lyra compare` goes on with it"

    if args.name:
        kept = load(home, name, args.name).answers
        if kept is None:
            raise InputError(f"{args.name!r} has no answers, since its pipeline has no step that answers")
        run = read_run(home, name, kept.run)
    else:
        complete, later = newest_complete(home, name)
        if complete is None:
            why = f"the run of {when(later.about.at)} {far(later)}" if later else f"`lyra compare {name}` asks for them"
            raise InputError(f"there are no answers of {name} to show: {why}")
        run = complete
        above = [f"a newer run, of {when(later.about.at)}, {far(later)}"] if later else []
    if args.allow_lost is not None and not run.about.against:
        raise InputError("--allow-lost is for a run that was compared with a saved result, by --against")
    judging, cut_short = (open_judging(run), "") if run.complete else (None, "it was stopped")
    done = show(run, judging, manifest, read_questions(questions_path(home, name)), above, cut_short)
    return _told(done, args, console, missed=len(done.rows) == (2 if done.against else 1))


def _told(done: Comparison, args: argparse.Namespace, console: _Console, missed: bool) -> int:
    """Say the comparison, and return the exit code that goes with it."""
    from dataclasses import asdict

    if args.json:
        console.say(json.dumps(asdict(done), default=_plain, indent=2))
    else:
        for line in _report(done, missed):
            console.say(line)
    if done.against and done.run and done.run.waiting:
        console.warn("not all answers are judged yet, so right and made up don't count")
    return _outcome(done, args.allow_lost or 0)


def _plain(left: Any) -> Any:
    """For JSON, what `asdict` leaves as it is: the time of a comparison, and which facts its answers had."""
    return left.isoformat() if isinstance(left, datetime) else left.model_dump()


def _outcome(done: Comparison, allowed: int) -> int:
    from lyra.measure import MADE_UP, RIGHT, SCORES

    if done.unfinished or any(row.failed for row in done.rows):
        return FAILED
    if done.against is None:
        return OK
    before, now = done.rows[0], done.baseline
    had = [name for name, share in (("found", before.found), ("silent", before.silent)) if share]
    had = had or [SCORES + name for name in before.scores]
    compared = {name for name, one in now.against.items() if one.pairs}
    facts, facts_now = (one.answers.had_facts if one.answers else {} for one in (before, now))
    if not had and (facts.keys() & facts_now.keys() or compared & {RIGHT, MADE_UP}):
        pass  # neither documents nor scores, but answers
    elif not had or not compared.issuperset(had):
        return FAILED  # nothing was judged, which is no pass
    # Questions that are worse off, by their documents or facts, and those without a score that they had.
    keys = {case.query for case in now.lost}
    lost = 0
    for key, then in before.results.items():
        scores = now.results[key].scores
        lost += any(score is not None and scores.get(name) is None for name, score in then.scores.items())
    gone = sum(one.had and key not in facts_now for key, one in facts.items())  # nobody knows any more
    counting = [name for name in now.against if name.startswith(SCORES) or name in (RIGHT, MADE_UP)]
    worse = any(now.against[name].verdict == "worse" for name in counting)
    return FAILED if worse or max(len(keys) + gone, lost) > allowed else OK


def _report(done: Comparison, missed: bool) -> Iterator[str]:
    """The comparison as text. `missed` lists the questions that the project misses as it is."""
    from lyra.report import errors, notes

    first, *others = done.rows
    yield (
        f"{done.project}, pipeline {done.pipeline}: {done.answerable} questions with an answer, "
        f"{done.unanswerable} without"
    )
    if done.against:
        yield f"before: the saved result {done.against}"
    yield from done.run.notes if done.run else []
    yield ""
    yield from _table(done.rows, done.lower_is_better)
    if done.run and (waiting := done.run.to_judge - done.run.judged):
        many = "1 answer waits" if waiting == 1 else f"{waiting} answers wait"
        yield f'\n{many} for a judge. Ask Claude: "Judge the answers of {done.project}"'
    for row in others:
        yield f"\n{row.name} against {first.name}"
        if not row.results:
            yield "  it failed at the first question"
        yield from _verdicts(row, done.lower_is_better)
        if row.won or row.lost:
            yield ""
        yield from _listed("  won   ", row.won)
        yield from _listed("  lost  ", row.lost)
    if missed and done.baseline.missed:
        yield f"\nmissed by {done.baseline.name}"
        yield from _listed("  ", done.baseline.missed)
    if failed := errors(done):
        yield "\nErrors"
    yield from (textwrap.indent(one, "  ") for one in failed)
    if said := notes(done):
        yield "\nNotes"
    yield from (f"  {note}" for note in said)
    if done.run and done.run.page:
        yield f"\nThe answers side by side: {done.run.page}"


def _table(rows: list[Row], lower_is_better: Collection[str]) -> Iterator[str]:
    """The numbers of each row in one line. If that is too long for a terminal, in several tables, of which one begins
    with what there is to say of the answers."""
    from dataclasses import replace

    from lyra.report import Column, columns

    def width(column: Column) -> int:
        return max(map(len, [column.name, *column.cells]))

    found = []
    for column in columns(rows, lower_is_better):
        if any(column.between):
            widths = max(map(len, column.cells)), max(map(len, column.between))
            cells = [f"{a:>{widths[0]}}  {b:<{widths[1]}}" for a, b in zip(column.cells, column.between, strict=True)]
            column = replace(column, name=column.name.ljust(len(cells[0])), cells=cells)
        found.append(column)
    names = ["", *(row.name for row in rows)]
    first = max(map(len, names))
    tables: list[list[Column]] = [[]]
    fits = first + sum(2 + width(column) for column in found) <= WIDTH
    for before, column in zip([None, *found], found, strict=False):
        wide = first + sum(2 + width(one) for one in [*tables[-1], column])
        answers = before and column.of_answers and not before.of_answers
        if not fits and tables[-1] and (wide > WIDTH or answers):
            tables.append([])
        tables[-1].append(column)
    for number, table in enumerate(tables):
        if number:
            yield ""
        for name, line in zip(names, zip(*([one.name, *one.cells] for one in table), strict=True), strict=True):
            cells = [cell.rjust(width(one)) for cell, one in zip(line, table, strict=True)]
            yield "  ".join([name.ljust(first), *cells]).rstrip()


def _verdicts(row: Row, lower_is_better: Collection[str]) -> Iterator[str]:
    from lyra.report import counts, p_value, title

    lines = [
        (title(measured, lower_is_better), one.verdict, counts(measured, one), p_value(one.p))
        for measured, one in row.against.items()
    ]
    widths = [max(map(len, column)) for column in zip(*lines, strict=True)]
    for line in lines:
        yield "  " + "  ".join(cell.ljust(width) for cell, width in zip(line, widths, strict=True)).rstrip()


def _listed(label: str, cases: list[Case]) -> Iterator[str]:
    for case in cases[:LISTED]:
        query = " ".join(case.query.split())
        cut = query if len(query) <= SHOWN else query[:SHOWN] + "\u2026"
        yield f"{label}{cut}" + (f"   {case.why}" if case.why else "")
    if len(cases) > LISTED:
        yield f"{' ' * len(label)}and {len(cases) - LISTED} more"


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


def _count(text: str) -> int:
    if not text.isdecimal():
        raise argparse.ArgumentTypeError(f"{text!r} isn't a number of questions")
    return int(text)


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

    says = "ask the project's own questions, and say what a variant or a change makes better or worse"
    compare = commands.add_parser("compare", parents=[common], help=says, description=f"{says}. {KEPT}")
    compare.add_argument("project", help="whose questions are asked")
    compare.add_argument("pipeline", nargs="?", help="can be left out if only one has a retrieve or rerank step")
    variant = "a variant of the manifest to compare with the project as it is; can be given more than once"
    compare.add_argument("--with", dest="variants", action="append", default=[], metavar="VARIANT", help=variant)
    compare.add_argument("--save", metavar="NAME", help="keep the result of the project as it is, without the variants")
    compare.add_argument("--replace", action="store_true", help="with --save: replace the result of that name")
    compare.add_argument("--against", metavar="NAME", help="judge against a saved result; exit 1 if questions are lost")
    allow = "with --against: how many questions may be lost (default: 0)"
    compare.add_argument("--allow-lost", type=_count, metavar="N", help=allow)
    compare.add_argument("--json", action="store_true", help="print everything as one JSON object")
    runs = "how often each question is asked in each row, 1 to 10 (default: 1)"
    compare.add_argument("--runs", type=int, default=1, metavar="N", help=runs)
    compare.add_argument(
        "--fresh", action="store_true", help="ask anew, instead of going on with the answers there are"
    )

    says = "show the answers that `compare` has kept, and what was judged of them, without running anything"
    answers = commands.add_parser("answers", parents=[common], help=says, description=f"{says}. {KEPT}")
    answers.add_argument("project", help="whose answers are shown")
    answers.add_argument("name", nargs="?", help="of a saved result (default: the newest comparison that is complete)")
    allow = "if it was against a saved result: how many questions may be lost (default: 0)"
    answers.add_argument("--allow-lost", type=_count, metavar="N", help=allow)
    answers.add_argument("--json", action="store_true", help="print everything as one JSON object")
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
    work = {"check": _check, "compare": _compare, "answers": _answers}[args.command]
    return _supervise(console, lambda: work(engine, args, console), engine.close)
