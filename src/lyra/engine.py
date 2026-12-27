"""Runs the stages and pipelines of every project in a Lyra home. The command line and the MCP server both call this.

An `Engine` may be used from several threads at once.
"""

from __future__ import annotations

import copy
import logging
import os
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from lyra.errors import ContractError, InputError, LyraError, ManifestError, NotFoundError, ShapeError, WorkerError
from lyra.lock import (
    LockStatus,
    Sample,
    StageLock,
    definition,
    differences,
    read_lock,
    target_commit,
    write_entry,
)
from lyra.manifest import Manifest, Stage, load_manifest, lyra_home
from lyra.models import KIND_INPUTS, KIND_RETURNS, Document, Param, StageDescription, StageOutput
from lyra.runtime.connector import Connector, ConnectorFactory, State
from lyra.runtime.http import HttpConnector
from lyra.runtime.process import PythonConnector

KEPT_RUNS = 20
CLOSE_WITHIN_S = 10.0
# How each canonical input is given, for people who got it wrong.
FORMS = {
    "query": "text",
    "answer": "text",
    "reference": "text",
    "documents": "list of {id, content, score, metadata}",
}


@dataclass(frozen=True)
class StageRun:
    """One finished call of a stage."""

    run_id: str  # `documents_from` takes it
    project: str
    stage: str
    output: StageOutput
    args: dict[str, Any]  # as used: the manifest's, with this run's over them
    warnings: list[str]  # the engine's, then the connector's own from `output.warnings`
    definition: str  # which version of the stage ran; `record_check` puts it in the lock
    documents_in: int | None = None  # how many documents it was given; None if it was given no list


@dataclass(frozen=True)
class StepError:
    type: str  # the name of a class in `lyra.errors`
    text: str


@dataclass(frozen=True)
class PipelineRun:
    """One run of a pipeline. `steps` holds the finished ones, each usable in `documents_from`."""

    project: str
    pipeline: str
    status: Literal["ok", "failed"]
    steps: list[StageRun]
    failed_step: str | None = None
    error: StepError | None = None


@dataclass(frozen=True)
class ProjectStatus:
    """A project as its files are now. A broken manifest has `problems` and no `manifest`."""

    name: str
    path: Path
    manifest: Manifest | None
    problems: list[str]
    state: State  # of the worker; always "running" when every stage has a `url`
    locks: dict[str, LockStatus]  # by stage
    inputs: dict[str, dict[str, bool]]  # by pipeline: what the caller gives, and whether it is required
    warnings: list[str]


@dataclass(frozen=True)
class StageView:
    """What a stage is and which arguments it takes."""

    project: str
    config: Stage  # as the manifest has it: kind, call or url, input, args, headers, time limits
    status: LockStatus
    checked_at: datetime | None  # when the lock entry was written, a stale one included
    description: StageDescription
    live: bool  # whether the target was asked, or the lock answered
    definition: str  # which version of the stage this is, as in `StageRun`
    warnings: list[str]

    @property
    def tunable(self) -> list[Param]:
        """The parameters `args` can set: those no input fills."""
        return [param for param in self.description.params if param.bound_to is None]


_Stamp = tuple[int, int] | None  # a file's modification time and size; None without a file
_UNREAD: _Stamp = (-1, -1)


def _stamp(path: Path) -> _Stamp:
    try:
        now = path.stat()
    except OSError:
        return None
    return now.st_mtime_ns, now.st_size


@dataclass(eq=False)
class _Workers:
    """The connectors made for one version of a project's environment, and how many callers hold them."""

    project: str
    environment: Any  # an edit that changes this needs a new worker
    users: int = 0
    retired: bool = False  # by an edit: nobody new gets these, and the last user has them stopped
    stopped: bool = False  # on request: those who still hold them get no further connector either
    connectors: dict[str, Connector] = field(default_factory=dict)  # by "call" and "url"
    # Per stage: the worker process and definition a live description is from, and the description.
    seen: dict[str, tuple[int | None, str, StageDescription]] = field(default_factory=dict)


@dataclass(frozen=True)
class _Project:
    """One reading of a project's files. A run keeps the reading it started with."""

    manifest: Manifest
    hooks: bytes
    stamps: tuple[_Stamp, _Stamp]  # of the manifest and the hooks file
    workers: _Workers
    entries: dict[str, StageLock] = field(default_factory=dict)
    lock_problem: str = ""
    lock_stamp: _Stamp = _UNREAD

    @property
    def name(self) -> str:
        return self.manifest.name

    def stage(self, name: str) -> Stage:
        if name not in self.manifest.stages:
            raise NotFoundError("stage", name, self.manifest.stages)
        return self.manifest.stages[name]

    def hooks_stamp(self) -> _Stamp:
        return _stamp(self.manifest.hooks) if self.manifest.hooks else None

    def steps(self, pipeline: str) -> list[Stage]:
        if pipeline not in self.manifest.pipelines:
            raise NotFoundError("pipeline", pipeline, self.manifest.pipelines)
        return [self.manifest.stages[step] for step in self.manifest.pipelines[pipeline].steps]

    def definition(self, stage: Stage) -> str:
        return definition(stage, self.hooks)

    def status(self, stage: Stage) -> LockStatus:
        entry = self.entries.get(stage.name)
        if entry is None:
            return "unchecked"
        return "checked" if entry.definition == self.definition(stage) else "stale"

    def checked(self, stage: Stage) -> StageLock | None:
        """The lock entry, if it is about the stage as it is now."""
        return self.entries[stage.name] if self.status(stage) == "checked" else None

    def advice(self, stage: Stage) -> str:
        """Why the shape of a result is being detected, and what to do about it."""
        why = {
            "unchecked": self.lock_problem or f"{self.name}.{stage.name} has never been checked",
            "stale": f"{self.name}.{stage.name} was changed in the manifest or its hooks after its last check",
            "checked": "the lock was left out of this run",
        }[self.status(stage)]
        return f"{why}, so the shape of its result was detected. `lyra check {self.name}` proves and records it"


class Engine:
    def __init__(self, home: Path | None = None, connectors: ConnectorFactory | None = None) -> None:
        self.home = Path(os.path.abspath(home)) if home else lyra_home()
        self._factory = connectors
        self._lock = threading.Lock()  # for bookkeeping and reading small files; never held while a connector works
        self._known: dict[str, _Project] = {}
        self._alive: list[_Workers] = []  # the retired ones included, until they are stopped
        self._closed = False
        self._runs: dict[str, StageRun] = {}  # the last ones, the oldest first
        self._count = 0

    def projects(self) -> list[ProjectStatus]:
        """Every manifest in the home, by name. Starts nothing."""
        found: list[tuple[Path, _Project | None, list[str], list[Connector]]] = []
        with self._bookkeeping() as unused:
            for path in self._paths(unused).values():
                target, problems = None, []
                try:
                    target = self._refresh(path, unused)
                except ManifestError as error:
                    problems = error.problems
                mine = [workers.connectors for workers in self._alive if workers.project == path.stem]
                found.append((path, target, problems, [kinds["call"] for kinds in mine if "call" in kinds]))
        return [copy.deepcopy(_status(*project)) for project in found]  # the caller's to change

    def describe(self, project: str, stage: str, live: bool = False) -> StageView:
        """From the lock when the stage is checked. Otherwise, or with `live`, the target is asked, which can take
        as long as a cold call."""
        with self._using(project) as target:
            config = target.stage(stage)
            entry = target.entries.get(stage)
            locked = None if live else target.checked(config)
            if locked:
                description = StageDescription(params=locked.params, accepts_extra=locked.accepts_extra, doc=locked.doc)
            else:
                description = self._signature(target, config, again=live)
            view = StageView(
                project=project,
                config=config,
                status=target.status(config),
                checked_at=entry.checked_at if entry else None,
                description=description,
                live=locked is None,
                definition=target.definition(config),
                warnings=[target.lock_problem] if target.lock_problem else [],
            )
            return copy.deepcopy(view)  # the caller's to change

    def run_stage(
        self,
        project: str,
        stage: str,
        input: dict[str, Any],
        args: dict[str, Any] | None = None,
        documents_from: str | None = None,
        use_lock: bool = True,
    ) -> StageRun:
        """Run one stage. `input` is in canonical names; `args` go over the manifest's for this run only.

        `documents_from` is the id of an earlier run whose documents are the input. `use_lock=False` ignores what the
        last check recorded and detects the shape of the result.
        """
        with self._using(project) as target:
            config = target.stage(stage)
            if documents_from is not None:
                if "documents" in input:
                    raise InputError(f"{project}.{stage}: give `documents` or `documents_from`, not both")
                input = {**input, "documents": self._documents_of(documents_from)}
            values, merged = _prepare(target, f"{project}.{stage}", [config], input, {stage: args or {}}, use_lock)
            return self._run(target, config, values, merged[stage], use_lock)

    def run_pipeline(
        self, project: str, pipeline: str, input: dict[str, Any], args: dict[str, dict[str, Any]] | None = None
    ) -> PipelineRun:
        """Run a pipeline's steps in order. `args` are per step: {step: {name: value}}.

        What is wrong with any step's input or args is raised before the first one runs. After that nothing is raised:
        a step that fails ends the run, and the result holds the error and every finished step.
        """
        with self._using(project) as target:
            steps = target.steps(pipeline)
            values, merged = _prepare(target, f"{project}.{pipeline}", steps, input, args or {})
            self._confirm_args(target, steps, merged)
            finished: list[StageRun] = []
            for stage in steps:
                given = {name: values[name] for name in stage.input if name in values}
                try:
                    run = self._run(target, stage, given, merged[stage.name])
                except LyraError as error:
                    reason = StepError(type(error).__name__, str(error))
                    return PipelineRun(project, pipeline, "failed", finished, stage.name, reason)
                finished.append(run)
                # Only what the kind must return: the documents of a generate step are often shortened previews.
                values.update(run.output.model_dump(include={KIND_RETURNS[stage.kind]}))
            return PipelineRun(project, pipeline, "ok", finished)

    def record_check(self, project: str, stage: str, description: StageDescription, run: StageRun) -> None:
        """Write what a check saw into the lock: a live description and a run of the stage without the lock."""
        with self._using(project) as target:
            target.stage(stage)
            entry = StageLock(
                checked_at=datetime.now(UTC).replace(microsecond=0),
                target_commit=target_commit(target.manifest.root),
                definition=run.definition,
                args=run.args,
                params=description.params,
                accepts_extra=description.accepts_extra,
                doc=description.doc,
                mapping=run.output.mapping,
                sample=Sample(
                    seconds=run.output.seconds,
                    documents=None if run.output.documents is None else len(run.output.documents),
                ),
            )
        with self._lock:
            write_entry(self._lock_path(project), stage, entry)
            if project in self._known:  # a second write can leave the file's time and size as they were
                self._known[project] = replace(self._known[project], lock_stamp=_UNREAD)

    def compare(self, project: str, stage: str, description: StageDescription) -> list[str] | None:
        """How the signature differs from the locked one, in words. None if the stage has never been checked."""
        with self._using(project) as target:
            entry = target.entries.get(target.stage(stage).name)
            if entry is None:
                return [target.lock_problem] if target.lock_problem else None
            return differences(entry, description)

    def stop(self, project: str) -> bool:
        """End the project's worker, a running call included. Returns whether there was one.

        The next run starts a new worker, which loads the target's code again.
        """
        with self._bookkeeping() as unused:
            self._known.pop(project, None)
            mine = [workers for workers in self._alive if workers.project == project]
            for workers in mine:
                workers.stopped = True
            if not mine:
                paths = self._paths(unused)
                if project not in paths:
                    raise NotFoundError("project", project, paths)
        return self._end(mine)

    def close(self) -> None:
        """Stop every worker at the same time, running calls included. The engine can't run anything afterwards."""
        with self._lock:
            self._closed = True
            self._known.clear()
            for workers in self._alive:
                workers.stopped = True
            connectors = [connector for workers in self._alive for connector in workers.connectors.values()]
        deadline = time.monotonic() + CLOSE_WITHIN_S
        # Daemon threads: one that hangs must not keep the process from ending.
        threads = [threading.Thread(target=connector.stop, daemon=True) for connector in connectors]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        if any(thread.is_alive() for thread in threads):
            logging.getLogger(__name__).warning("a worker is still stopping after %s s", CLOSE_WITHIN_S)

    def _run(
        self, target: _Project, stage: Stage, input: dict[str, Any], args: dict[str, Any], use_lock: bool = True
    ) -> StageRun:
        entry = target.checked(stage) if use_lock else None
        warnings, mapping = [], stage.output
        if entry is None:
            warnings.append(target.advice(stage))
        else:
            live = self._fitting_signature(target, stage, entry, [*(stage.input[name] for name in input), *args])
            changes = differences(entry, live)
            if changes:
                warnings.append(
                    f"{target.name}.{stage.name} has changed since its check of {entry.checked_at:%Y-%m-%d}: "
                    f"{'; '.join(changes)}. `lyra check {target.name}` records it as it is now"
                )
            mapping = entry.mapping.model_copy(update=stage.output.model_dump(exclude_none=True))
        # From an empty list the check couldn't tell where a document keeps its fields.
        detect = entry is None or entry.sample.documents == 0
        try:
            output = self._connector(target, stage).call(stage, input, args, mapping, detect)
        except ShapeError as error:
            if entry is None:
                raise
            message = f"{error}\n{_since_check(target.name, entry, args)}"
            raise ShapeError(message, error.field, error.path, error.found) from error
        kept = output.model_copy(deep=True)  # the caller may change what it gets
        with self._lock:
            self._count += 1
            run = StageRun(
                run_id=f"r{self._count}",
                project=target.name,
                stage=stage.name,
                output=output,
                args=args,
                warnings=warnings + output.warnings,
                definition=target.definition(stage),
                documents_in=len(input["documents"]) if "documents" in input else None,
            )
            self._runs[run.run_id] = replace(run, output=kept)
            if len(self._runs) > KEPT_RUNS:
                del self._runs[next(iter(self._runs))]
        return run

    def _documents_of(self, run_id: str) -> list[dict[str, Any]]:
        with self._lock:
            run, known = self._runs.get(run_id), list(self._runs)
        if run is None:
            raise NotFoundError("run", run_id, known)
        if run.output.documents is None:
            raise InputError(f"run {run_id} ({run.project}.{run.stage}) returned no documents")
        return [document.model_dump() for document in run.output.documents]

    def _confirm_args(self, target: _Project, steps: list[Stage], args: dict[str, dict[str, Any]]) -> None:
        """Refuse the args no step takes. One the lock doesn't know may be new, so the target is asked."""
        refused: list[ContractError] = []
        for stage in steps:
            entry = target.checked(stage)
            if entry and _unknown(args[stage.name], entry):
                try:
                    self._fitting_signature(target, stage, entry, list(args[stage.name]))
                except ContractError as error:
                    refused.append(error)
        if len(refused) == 1:
            raise refused[0]
        if refused:
            raise ContractError("\n".join(map(str, refused)))

    def _fitting_signature(
        self, target: _Project, stage: Stage, entry: StageLock, passed: list[str]
    ) -> StageDescription:
        """The target's signature as it is now. ContractError if it doesn't take every name in `passed`."""
        live = self._signature(target, stage)
        refused = _unknown(passed, live)
        if refused:
            locked = {param.name for param in entry.params}
            gone = ", ".join(f"`{name}`" for name in refused if name in locked)
            never = ", ".join(f"`{name}`" for name in refused if name not in locked)
            what = [f"no longer has {gone}, seen at its check of {entry.checked_at:%Y-%m-%d}"] if gone else []
            what += [f"has no parameter {never}"] if never else []
            raise ContractError(f"{target.name}.{stage.name} {' and '.join(what)}", copy.deepcopy(live.params))
        return live

    def _signature(self, target: _Project, stage: Stage, again: bool = False) -> StageDescription:
        """Asks the target once per worker process, or `again`."""
        connector, now = self._connector(target, stage), target.definition(stage)
        worker, seen = connector.worker_id(), target.workers.seen.get(stage.name)
        if seen and not again and worker is not None and seen[:2] == (worker, now):
            return seen[2]
        description = connector.describe(stage)
        target.workers.seen[stage.name] = (connector.worker_id(), now, description)
        return description

    def _connector(self, target: _Project, stage: Stage) -> Connector:
        kind = "call" if stage.call else "url"
        with self._lock:
            if self._closed or target.workers.stopped:
                raise WorkerError(f"{target.name} was stopped, so {stage.name} wasn't run")
            connectors = target.workers.connectors
            if kind not in connectors:
                factory = self._factory or (PythonConnector if stage.call else HttpConnector)
                connectors[kind] = factory(target.manifest)
            return connectors[kind]

    @contextmanager
    def _using(self, project: str) -> Iterator[_Project]:
        """The project as its files are now. Its workers aren't stopped for an edit while somebody is in here."""
        with self._bookkeeping() as unused:
            target = self._read(project, unused)
            target.workers.users += 1
        try:
            yield target
        finally:
            with self._bookkeeping() as unused:
                target.workers.users -= 1
                if target.workers.retired and not target.workers.users:
                    unused.append(target.workers)

    @contextmanager
    def _bookkeeping(self) -> Iterator[list[_Workers]]:
        """Holds the lock. Workers put into the list are stopped once it is free again, also after an error."""
        unused: list[_Workers] = []
        try:
            with self._lock:
                yield unused
        finally:
            self._end(unused)

    def _end(self, ended: list[_Workers]) -> bool:
        """Stops them for good. Needs the lock to be free."""
        running = any([connector.stop() for workers in ended for connector in workers.connectors.values()])
        with self._lock:
            self._alive = [workers for workers in self._alive if workers not in ended]
        return running

    def _paths(self, unused: list[_Workers]) -> dict[str, Path]:
        """The manifests there are, by project. Needs the lock."""
        paths = {path.stem: path for path in sorted((self.home / "projects").glob("*.toml"))}
        for gone in self._known.keys() - paths.keys():
            self._retire(gone, unused)
        return paths

    def _read(self, project: str, unused: list[_Workers]) -> _Project:
        paths = self._paths(unused)
        if project not in paths:  # only names from the listing: a caller's text never becomes a path
            raise NotFoundError("project", project, paths)
        return self._refresh(paths[project], unused)

    def _refresh(self, path: Path, unused: list[_Workers]) -> _Project:
        """The project of a manifest, read again as far as its files have changed. Needs the lock."""
        known = self._known.get(path.stem)
        if known is None or known.stamps != (_stamp(path), known.hooks_stamp()):
            known = self._load(path, unused)
        stamp = _stamp(self._lock_path(path.stem))
        if stamp != known.lock_stamp:
            known = self._with_lock(known, stamp)
        self._known[path.stem] = known
        return known

    def _load(self, path: Path, unused: list[_Workers]) -> _Project:
        """Reads a manifest and its hooks. The workers stay unless something they started from has changed.

        A file that can't be read or makes no sense may be half saved, so only the next good reading decides.
        """
        stamp = _stamp(path)  # before reading, so a later edit is seen as one
        manifest = load_manifest(path)
        hooks_stamp = _stamp(manifest.hooks) if manifest.hooks else None
        try:
            hooks = manifest.hooks.read_bytes() if manifest.hooks else b""
        except OSError as error:
            raise ManifestError([f"{path.name}: hooks: can't be read: {error}"]) from error
        environment = (manifest.python, manifest.root, manifest.env, manifest.idle_timeout_s, manifest.hooks, hooks)
        known = self._known.get(path.stem)
        if known and known.workers.environment == environment:
            workers = known.workers
        else:
            self._retire(path.stem, unused)
            workers = _Workers(path.stem, environment)
            self._alive.append(workers)
        return _Project(manifest, hooks, (stamp, hooks_stamp), workers)

    def _retire(self, project: str, unused: list[_Workers]) -> None:
        known = self._known.pop(project, None)
        if known:
            known.workers.retired = True
            if not known.workers.users:
                unused.append(known.workers)

    def _lock_path(self, project: str) -> Path:
        return self.home / "locks" / f"{project}.json"

    def _with_lock(self, known: _Project, stamp: _Stamp) -> _Project:
        path = self._lock_path(known.name)
        try:
            return replace(known, entries=read_lock(path), lock_problem="", lock_stamp=stamp)
        except (OSError, ValueError) as error:
            problem = f"the lock {path} can't be read ({error})"
            if isinstance(error, OSError):
                stamp = _UNREAD  # perhaps only for a moment, so the next call tries again
        return replace(known, entries={}, lock_problem=problem, lock_stamp=stamp)


def _status(path: Path, target: _Project | None, problems: list[str], workers: list[Connector]) -> ProjectStatus:
    states = {connector.state() for connector in workers}
    state: State = "busy" if "busy" in states else "running" if "running" in states else "stopped"
    if target is None:
        return ProjectStatus(path.stem, path, None, problems, state, {}, {}, [])
    stages = target.manifest.stages
    if all(stage.url for stage in stages.values()):
        state = "running"
    entries = {name: target.checked(stage) for name, stage in stages.items()}
    return ProjectStatus(
        name=path.stem,
        path=path,
        manifest=target.manifest,
        problems=[],
        state=state,
        locks={name: target.status(stage) for name, stage in stages.items()},
        inputs={name: _takes(target.steps(name), entries) for name in target.manifest.pipelines},
        warnings=[target.lock_problem] if target.lock_problem else [],
    )


def _since_check(project: str, entry: StageLock, args: dict[str, Any]) -> str:
    """What could explain a result that no longer has the shape the check saw."""
    changed = [
        f"`{name}`: {repr(args[name]) if name in args else 'not set'}, "
        f"{repr(entry.args[name]) if name in entry.args else 'not set'} at the check"
        for name in {**entry.args, **args}
        if (name in args, args.get(name)) != (name in entry.args, entry.args.get(name))
    ]
    day = f"{entry.checked_at:%Y-%m-%d}"
    if changed:
        return f"This run's args differ from those of the check of {day}: {'; '.join(changed)}"
    return f"The result had another shape at the check of {day}. `lyra check {project}` detects and records the new one"


def _unknown(names: Iterable[str], signature: StageLock | StageDescription) -> list[str]:
    """Those of the names that the function doesn't take."""
    known = {param.name for param in signature.params}
    return [] if signature.accepts_extra else [name for name in names if name not in known]


def _prepare(
    target: _Project, where: str, steps: list[Stage], input: dict[str, Any], args: dict[str, Any], use_lock: bool = True
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """The input in canonical form and each step's merged args. One error names everything wrong with them."""
    entries = {stage.name: target.checked(stage) if use_lock else None for stage in steps}
    takes = _takes(steps, entries)
    values, problems = _read_input(steps, takes, input)
    for name, given in args.items():
        if name not in entries:
            problems.append(f"`{name}` isn't a step (args are given per step: {', '.join(entries)})")
        elif not isinstance(given, dict):
            problems.append(f"the args of `{name}` must be names with values, not {type(given).__name__}")
    unknown, merged = [], {}
    for stage in steps:
        given = args.get(stage.name)
        merged[stage.name] = copy.deepcopy({**stage.args, **(given if isinstance(given, dict) else {})})
        for canonical, parameter in stage.input.items():
            if parameter in merged[stage.name]:
                problems.append(f"arg `{parameter}` of {stage.name} is already filled by the input `{canonical}`")
        entry = entries[stage.name]
        if entry:
            unknown += [
                f"{stage.name} had no parameter `{name}` when checked" for name in _unknown(merged[stage.name], entry)
            ]
    if problems:
        needs = [f"{name} ({FORMS[name]}{', required' if must else ''})" for name, must in takes.items()]
        raise InputError(f"{where}: {'; '.join(problems + unknown)}. It takes {', '.join(needs)}")
    return values, merged


def _takes(steps: list[Stage], entries: dict[str, StageLock | None]) -> dict[str, bool]:
    """The inputs a caller gives for these steps, those an earlier step supplies left out: name -> required.

    Required is what the kind requires, or the target's own signature as the lock has it.
    """
    takes: dict[str, bool] = {}
    supplied: set[str] = set()
    for stage in steps:
        entry = entries[stage.name]
        by_target = {param.bound_to for param in entry.params if param.required} if entry else set()
        for name, by_kind in KIND_INPUTS[stage.kind].items():
            if name in stage.input and name not in supplied:
                takes[name] = takes.get(name, False) or by_kind or name in by_target
        supplied.add(KIND_RETURNS[stage.kind])
    return takes


def _read_input(steps: list[Stage], takes: dict[str, bool], input: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    values: dict[str, Any] = {}
    problems = [f"`{name}` is missing" for name, must in takes.items() if must and name not in input]
    for name, value in input.items():
        if name not in takes:
            if any(name in stage.input for stage in steps):
                problems.append(f"`{name}` can't be given: an earlier step supplies it")
            elif any(name in KIND_INPUTS[stage.kind] for stage in steps):
                problems.append(f"`{name}` can't be given: the manifest doesn't map it")
            else:
                problems.append(f"unknown input `{name}`")
        elif name == "documents":
            values[name], wrong = _read_documents(value)
            problems += wrong
        elif isinstance(value, str):
            values[name] = value
        else:
            problems.append(f"`{name}` must be text, not {type(value).__name__}")
    return values, problems


def _read_documents(value: Any) -> tuple[list[dict[str, Any]], list[str]]:
    if not isinstance(value, list):
        return [], [f"`documents` must be a list, not {type(value).__name__}"]
    documents, problems = [], []
    for index, item in enumerate(value):
        try:
            documents.append(Document.model_validate(item).model_dump())
        except ValidationError as error:
            for problem in error.errors():
                key = "".join(f".{part}" for part in problem["loc"])
                problems.append(f"`documents[{index}]{key}`: {problem['msg']}")
    if len(problems) > 5:
        problems[5:] = [f"and {len(problems) - 5} more like these"]
    return documents, problems
