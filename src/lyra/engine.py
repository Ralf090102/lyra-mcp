"""Runs the stages and pipelines of every project in a Lyra home. The command line and the MCP server both call this.

An `Engine` may be used from several threads at once.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import logging
import os
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

from pydantic import ValidationError

from lyra.errors import (
    ContractError,
    InputError,
    LyraError,
    ManifestError,
    NotFoundError,
    ShapeError,
    TrialStopped,
    WorkerError,
)
from lyra.lock import (
    LockStatus,
    Sample,
    StageLock,
    definition,
    differences,
    patiently,
    read_lock,
    target_commit,
    write_entry,
)
from lyra.manifest import Manifest, Stage, Variant, load_manifest, lyra_home
from lyra.models import KIND_INPUTS, KIND_RETURNS, Document, Param, StageDescription, StageOutput
from lyra.runtime.connector import Connector, ConnectorFactory, State
from lyra.runtime.http import HttpConnector
from lyra.runtime.process import PythonConnector

KEPT_RUNS = 20
CLOSE_WITHIN_S = 10.0
UNCHANGED = Variant()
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

    run_id: str  # `documents_from` takes it; empty for a run of a trial, which isn't kept
    project: str
    stage: str
    output: StageOutput
    args: dict[str, Any]  # as used: the manifest's, with this run's over them
    warnings: list[str]  # the engine's, then the connector's own from `output.warnings`
    definition: str  # which version of the stage ran; `record_check` puts it in the lock
    documents_in: int | None = None  # how many documents it was given; None if it was given no list
    # Of a generate stage, the texts that its model had in front of it: as the stage says itself, else the contents of
    # the documents passed in. None if neither says so.
    given: list[str] | None = None
    inputs: str = ""  # of a generate stage in a trial: stands for everything it got, so its answer can be used again
    reused: bool = False  # it wasn't called: this is the output of an earlier call that got the same


@dataclass(frozen=True)
class StepError:
    type: str  # the name of a class in `lyra.errors`
    text: str
    raised: LyraError | None = field(default=None, compare=False, repr=False)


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
    state: State  # of the worker: "busy" during a trial, else always "running" when every stage has a `url`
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
    calls: int = 0  # how many of the users may ask the process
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


@dataclass(frozen=True)
class Plan:
    """A pipeline under a variant, for the runs of the trial that made it."""

    pipeline: str
    steps: list[Stage]
    args: dict[str, dict[str, Any]]  # by step: the manifest's, with the variant's over them
    env: dict[str, str]  # the manifest's, with the variant's over it
    inputs: dict[str, bool]  # what a run gives, and whether it is required
    _warned: set[str] = field(default_factory=set, compare=False, repr=False)  # steps that have run once

    @property
    def answer_step(self) -> Stage | None:
        """The one whose answer is the pipeline's."""
        return next((stage for stage in reversed(self.steps) if stage.kind == "generate"), None)

    @property
    def says_what_was_given(self) -> bool:
        """Whether every answer will come with what its model was given. Without that nobody can judge it."""
        stage = self.answer_step
        if stage is None:
            return False
        before = self.steps[: self.steps.index(stage)]
        passed_in = "documents" in stage.input and any(KIND_RETURNS[one.kind] == "documents" for one in before)
        return stage.output.given is not None or passed_in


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
        self._trials: dict[str, Trial] = {}  # by project, which it has to itself

    def projects(self) -> list[ProjectStatus]:
        """Every manifest in the home, by name. Starts nothing."""
        found: list[tuple[Path, _Project | None, list[str], list[Connector], bool]] = []
        with self._bookkeeping() as unused:
            for path in self._paths(unused).values():
                target, problems = None, []
                try:
                    target = self._refresh(path, unused)
                except ManifestError as error:
                    problems = error.problems
                mine = [workers.connectors for workers in self._alive if workers.project == path.stem]
                asked = [kinds["call"] for kinds in mine if "call" in kinds]
                found.append((path, target, problems, asked, path.stem in self._trials))
        return [copy.deepcopy(_status(*project)) for project in found]  # the caller's to change

    def describe(self, project: str, stage: str, live: bool = False) -> StageView:
        """From the lock when the stage is checked. Otherwise, or with `live`, the target is asked, which can take
        as long as a cold call."""

        def asked(target: _Project) -> list[Stage]:
            config = target.stage(stage)
            return [config] if live or not target.checked(config) else []

        with self._using(project, asked) as target:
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
        with self._using(project, lambda target: [target.stage(stage)]) as target:
            config = target.stage(stage)
            if documents_from is not None:
                if "documents" in input:
                    raise InputError(f"{project}.{stage}: give `documents` or `documents_from`, not both")
                input = {**input, "documents": self._documents_of(documents_from)}
            values, merged = _prepare(target, f"{project}.{stage}", [config], input, {stage: args or {}}, use_lock)
            return self._keep(self._run(target, config, values, merged[stage], use_lock))

    def run_pipeline(
        self, project: str, pipeline: str, input: dict[str, Any], args: dict[str, dict[str, Any]] | None = None
    ) -> PipelineRun:
        """Run a pipeline's steps in order. `args` are per step: {step: {name: value}}.

        What is wrong with any step's input or args is raised before the first one runs. After that nothing is raised:
        a step that fails ends the run, and the result holds the error and every finished step.
        """
        with self._using(project, lambda target: target.steps(pipeline)) as target:
            steps = target.steps(pipeline)
            values, merged = _prepare(target, f"{project}.{pipeline}", steps, input, args or {})
            self._confirm_args(target, steps, merged)
            return _in_order(
                project,
                pipeline,
                steps,
                values,
                lambda stage, given: self._keep(self._run(target, stage, given, merged[stage.name])),
            )

    @contextmanager
    def trial(self, project: str, fresh: bool = False) -> Iterator[Trial]:
        """The project for many runs in a row, with nothing else in between: until the end, every other call that
        needs its process is refused. WorkerError if one is under way.

        `fresh` starts the process anew before the first run, so that code changed since is loaded.
        """
        with self._bookkeeping() as unused:
            target = self._read(project, unused)
            if project in self._trials:
                raise WorkerError(_taken(project))
            if any(workers.calls for workers in self._alive if workers.project == project):
                raise WorkerError(
                    f"a call of {project} is running, and a comparison needs its process to itself. Wait until the "
                    "call has ended, or end it with `stop_project`"
                )
            own = _Workers(project, environment=None)
            trial = self._trials[project] = Trial(self, target, own, fresh)
            target.workers.users += 1
            # Those an edit has replaced may still be ending.
            unused += [
                workers for workers in self._alive if workers.project == project and workers is not target.workers
            ]
            self._alive.append(own)
        try:
            yield trial
        finally:
            trial.close()
            self._release(target)
            self._free(project, trial)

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
            trial = self._trials.get(project)
        running = self._end(mine)
        if trial:  # it can't start anything again, so the project needn't wait until its holder has noticed
            self._free(project, trial)
        return running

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
        return _finished(target, stage, input, args, output, warnings + output.warnings)

    def _keep(self, run: StageRun) -> StageRun:
        """The run with an id, under which `documents_from` finds it."""
        kept = run.output.model_copy(deep=True)  # the caller may change what it gets
        with self._lock:
            self._count += 1
            run = replace(run, run_id=f"r{self._count}")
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
    def _using(self, project: str, asked: Callable[[_Project], list[Stage]] = lambda target: []) -> Iterator[_Project]:
        """The project as its files are now. Its workers aren't stopped for an edit while somebody is in here.

        `asked` are the stages whose target may be asked. If one of them needs the project's process and a trial has
        it, this raises WorkerError.
        """
        with self._bookkeeping() as unused:
            target = self._read(project, unused)
            calls = any(stage.call for stage in asked(target))
            if calls and project in self._trials:
                raise WorkerError(_taken(project))
            target.workers.calls += calls
            target.workers.users += 1
        try:
            yield target
        finally:
            self._release(target, calls)

    def _release(self, target: _Project, calls: bool = False) -> None:
        with self._bookkeeping() as unused:
            target.workers.calls -= calls
            target.workers.users -= 1
            if target.workers.retired and not target.workers.users:
                unused.append(target.workers)

    def _free(self, project: str, trial: Trial) -> None:
        """The end of a trial, unless it has been stopped and another one has the project now."""
        with self._lock:
            if self._trials.get(project) is trial:
                del self._trials[project]

    def _end_process(self, workers: _Workers) -> None:
        """End the process and wait until it is gone. The next call starts another one."""
        connector = workers.connectors.get("call")
        if connector is None:
            return
        connector.stop()
        with self._lock:
            del workers.connectors["call"]  # it can't start again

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
        # A list, since the thread of a trial may be taking one out.
        running = any([connector.stop() for workers in ended for connector in list(workers.connectors.values())])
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


class Trial:
    """A project held for many runs in a row, by the thread that opened it. `Engine.trial` makes one.

    It uses the manifest, the hooks and the lock as they were when it opened, and never has two processes at once.
    After `Engine.stop` or `Engine.close`, `plan` and `run` raise TrialStopped.
    """

    def __init__(self, engine: Engine, target: _Project, own: _Workers, fresh: bool) -> None:
        self._engine, self._target, self._fresh = engine, target, fresh
        self._own = own  # for processes that nobody else can use: they have another environment, or hooks of old
        self._now = target  # what the process that may be there was started from
        self._copy: Path | None = None  # of the hooks as they were
        self._over = False

    @property
    def manifest(self) -> Manifest:
        """As it was when the trial opened."""
        return self._target.manifest

    @property
    def hooks(self) -> bytes:
        """What the hooks file held then; empty without one."""
        return self._target.hooks

    def start_anew(self) -> None:
        """Have the next run start the process anew, so that code changed since is loaded."""
        self._fresh = True

    def plan(self, pipeline: str, variant: Variant = UNCHANGED) -> Plan:
        """What the pipeline would run under the variant. InputError if that can't work, as far as the manifest and
        the lock can tell. Starts nothing."""
        self._check()
        target, name = self._target, variant.pipeline or pipeline
        try:
            steps = target.steps(name)
        except NotFoundError as error:
            raise InputError(str(error)) from error
        entries = {stage.name: target.checked(stage) for stage in steps}
        merged, problems, unknown = _merge(steps, entries, variant.args)
        if problems or unknown:
            advice = f". `lyra check {target.name}` records parameters that are new" if unknown else ""
            raise InputError(f"{target.name}.{name}: {'; '.join(problems + unknown)}{advice}")
        env = {**target.manifest.env, **variant.env}
        return Plan(name, steps, merged, env, _takes(steps, entries))

    def run(
        self, plan: Plan, input: dict[str, Any], answered: Mapping[str, StageOutput] = MappingProxyType({})
    ) -> PipelineRun:
        """Run a plan, as `Engine.run_pipeline` runs a pipeline. A process that dies fails this run only.

        `answered` has outputs of generate stages by the `inputs` of their runs. A stage that would get the same again
        isn't called. They have to come from the same code, since nothing here can see an edit.
        """
        self._check()
        values, problems = _read_input(plan.steps, plan.inputs, input)
        if problems:
            raise _wrong_input(f"{self._target.name}.{plan.pipeline}", problems, plan.inputs)
        target = self._ready(plan.env)

        def one(stage: Stage, given: dict[str, Any]) -> StageRun:
            args = copy.deepcopy(plan.args[stage.name])
            inputs = _digest(target, stage, args, plan.env, given) if stage.kind == "generate" else ""
            if inputs and inputs in answered:
                run = _finished(target, stage, given, args, answered[inputs], [])
                return replace(run, inputs=inputs, reused=True)
            run = replace(self._engine._run(target, stage, given, args), inputs=inputs)
            if stage.name in plan._warned:
                return replace(run, warnings=run.output.warnings)
            plan._warned.add(stage.name)
            return run

        done = _in_order(target.name, plan.pipeline, plan.steps, values, one)
        if done.status == "failed":
            self._check()
        return done

    def close(self) -> None:
        """End what nobody else can use. The process with the project's own environment stays."""
        self._over = True
        self._engine._end([self._own])
        if self._copy:
            with contextlib.suppress(OSError):
                patiently(self._copy.unlink, 2.0)  # a scanner may be reading it

    def _check(self) -> None:
        with self._engine._lock:
            stopped = self._engine._closed or self._own.stopped
        if stopped:
            raise TrialStopped(f"{self._target.name} was stopped, which ended the comparison")
        if self._over:
            raise WorkerError(f"this trial of {self._target.name} is over")

    def _ready(self, env: dict[str, str]) -> _Project:
        """The project with this environment, once no process with another one is left.

        Without a process there is a new connector too: the next one would load the hooks as they are now.
        """
        connector = self._now.workers.connectors.get("call")
        if connector and connector.worker_id() is not None and env == self._now.manifest.env and not self._fresh:
            return self._now
        self._engine._end_process(self._now.workers)
        self._fresh = False
        manifest = self._target.manifest.model_copy(update={"env": env, "hooks": self._hooks()})
        same = manifest == self._target.manifest
        self._now = self._target if same else replace(self._target, manifest=manifest, workers=self._own)
        return self._now

    def _hooks(self) -> Path | None:
        """The hooks file for a new process: a copy, if the file has been changed since the trial opened. It lies beside
        the original if it can, since hooks can look for other files there."""
        path = self._target.manifest.hooks
        if path is None:
            return None
        with contextlib.suppress(OSError):
            if path.read_bytes() == self._target.hooks:
                return path
        if self._copy is None or not self._copy.exists():
            try:
                self._copy = _written(self._target.hooks, path, path.parent)
            except OSError:  # the folder is gone, or may only be read
                try:
                    self._copy = _written(self._target.hooks, path, None)
                except OSError as error:
                    message = (
                        f"{path.name} was changed during the comparison, and its old version can't be kept: {error}"
                    )
                    raise WorkerError(message) from error
        return self._copy


def _written(hooks: bytes, path: Path, folder: Path | None) -> Path:
    """A new file with these hooks, in the folder or else where the system keeps temporary files."""
    with tempfile.NamedTemporaryFile(dir=folder, prefix=f".{path.stem}-", suffix=".py", delete=False) as file:
        copy = Path(file.name)
    try:
        copy.write_bytes(hooks)
    except OSError:  # no space is left, say
        copy.unlink(missing_ok=True)
        raise
    return copy


def _finished(
    target: _Project,
    stage: Stage,
    input: dict[str, Any],
    args: dict[str, Any],
    output: StageOutput,
    warnings: list[str],
) -> StageRun:
    documents = input.get("documents")
    given = output.given
    if given is None and stage.kind == "generate" and documents is not None:
        given = [document["content"] for document in documents]
    return StageRun(
        run_id="",
        project=target.name,
        stage=stage.name,
        output=output,
        args=args,
        warnings=warnings,
        definition=target.definition(stage),
        documents_in=None if documents is None else len(documents),
        given=given,
    )


def _digest(target: _Project, stage: Stage, args: dict[str, Any], env: dict[str, str], input: dict[str, Any]) -> str:
    """The same only for the same stage with the same args, environment and input."""
    everything = json.dumps([stage.name, target.definition(stage), args, env, input])
    return hashlib.sha256(everything.encode("ascii")).hexdigest()


def _taken(project: str) -> str:
    return f"a comparison is running on {project}, which has its process to itself. `stop_project` ends it"


def _in_order(
    project: str,
    pipeline: str,
    steps: list[Stage],
    values: dict[str, Any],
    run: Callable[[Stage, dict[str, Any]], StageRun],
) -> PipelineRun:
    """Runs the steps, each with what those before it returned, up to the first that fails."""
    finished: list[StageRun] = []
    for stage in steps:
        try:
            done = run(stage, {name: values[name] for name in stage.input if name in values})
        except LyraError as error:
            reason = StepError(type(error).__name__, str(error), error)
            return PipelineRun(project, pipeline, "failed", finished, stage.name, reason)
        finished.append(done)
        # Only what the kind must return: the documents of a generate step are often shortened previews.
        values.update(done.output.model_dump(include={KIND_RETURNS[stage.kind]}))
    return PipelineRun(project, pipeline, "ok", finished)


def _status(
    path: Path, target: _Project | None, problems: list[str], workers: list[Connector], on_trial: bool
) -> ProjectStatus:
    states = {connector.state() for connector in workers}
    state: State = "busy" if on_trial or "busy" in states else "running" if "running" in states else "stopped"
    if target is None:
        return ProjectStatus(path.stem, path, None, problems, state, {}, {}, [])
    stages = target.manifest.stages
    if all(stage.url for stage in stages.values()) and not on_trial:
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
    merged, wrong, unknown = _merge(steps, entries, args)
    if problems or wrong:
        raise _wrong_input(where, problems + wrong + unknown, takes)
    return values, merged


def _wrong_input(where: str, problems: list[str], takes: dict[str, bool]) -> InputError:
    needs = [f"{name} ({FORMS[name]}{', required' if must else ''})" for name, must in takes.items()]
    return InputError(f"{where}: {'; '.join(problems)}. It takes {', '.join(needs)}")


def _merge(
    steps: list[Stage], entries: dict[str, StageLock | None], args: dict[str, Any]
) -> tuple[dict[str, dict[str, Any]], list[str], list[str]]:
    """Each step's args with those of the manifest under them, what is wrong with them, and those that the function
    didn't take when it was checked."""
    problems = []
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
        if entry and (strange := _unknown(merged[stage.name], entry)):
            names = ", ".join(f"`{name}`" for name in strange)
            takes = ", ".join(param.name for param in entry.params if param.bound_to is None) or "no args"
            unknown.append(f"{stage.name} had no parameter {names} when checked (it takes {takes})")
    return merged, problems, unknown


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
