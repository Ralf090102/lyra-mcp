"""Runs the stages and pipelines of every project in a Lyra home. The command line and the MCP server both call this."""

from __future__ import annotations

import copy
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from lyra.errors import ContractError, InputError, ManifestError, NotFoundError, ShapeError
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
from lyra.runtime.connector import Connector, ConnectorFactory
from lyra.runtime.http import HttpConnector
from lyra.runtime.process import PythonConnector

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


@dataclass(frozen=True)
class StageView:
    """What a stage is and which arguments it takes."""

    project: str
    config: Stage  # as the manifest has it: kind, call or url, input, args, headers, time limits
    status: LockStatus
    checked_at: datetime | None  # when the lock entry was written, a stale one included
    description: StageDescription
    live: bool  # whether the target was asked, or the lock answered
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


@dataclass
class _Workers:
    """The connectors made for one version of a project's environment, and how many callers hold them."""

    project: str
    environment: Any  # an edit that changes this needs a new worker
    users: int = 0
    retired: bool = False  # nobody new gets these; the last user has them stopped
    connectors: dict[str, Connector] = field(default_factory=dict)  # by "call" and "url"
    # Per stage: the worker process and definition a live description is from, and the description.
    seen: dict[str, tuple[int | None, str, StageDescription]] = field(default_factory=dict)

    def stop(self) -> bool:
        return any([connector.stop() for connector in self.connectors.values()])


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
        self.home = home or lyra_home()
        self._factory = connectors
        self._lock = threading.Lock()  # for bookkeeping and reading small files; never held while a connector works
        self._known: dict[str, _Project] = {}
        self._count = 0

    def describe(self, project: str, stage: str, live: bool = False) -> StageView:
        """From the lock when the stage is checked. Otherwise, or with `live`, the target is asked, which can take
        as long as a cold call."""
        with self._using(project) as target:
            config = target.stage(stage)
            entry = target.entries.get(stage)
            locked = None if live else target.checked(config)
            if locked:
                description = StageDescription(params=locked.params, accepts_extra=locked.accepts_extra)
            else:
                description = self._signature(target, config, again=live)
            return StageView(
                project=project,
                config=config,
                status=target.status(config),
                checked_at=entry.checked_at if entry else None,
                description=description,
                live=locked is None,
                warnings=[target.lock_problem] if target.lock_problem else [],
            )

    def run_stage(
        self,
        project: str,
        stage: str,
        input: dict[str, Any],
        args: dict[str, Any] | None = None,
        use_lock: bool = True,
    ) -> StageRun:
        """Run one stage. `input` is in canonical names; `args` go over the manifest's for this run only.

        `use_lock=False` ignores what the last check recorded and detects the shape of the result.
        """
        with self._using(project) as target:
            config = target.stage(stage)
            values, merged = _prepare(
                target, f"{project}.{stage}", [config], input, {stage: args or {}}, use_lock=use_lock
            )
            return self._run(target, config, values, merged[stage], use_lock)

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

    def compare(self, project: str, stage: str, description: StageDescription) -> list[str]:
        """How the signature differs from the locked one, in words. A stage without a lock entry differs."""
        with self._using(project) as target:
            entry = target.entries.get(target.stage(stage).name)
            if entry is None:
                return [target.lock_problem or "it has never been checked, so there is nothing to compare with"]
            return differences(entry, description)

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
        try:
            output = self._connector(target, stage).call(stage, input, args, mapping, detect=entry is None)
        except ShapeError as error:
            if entry is None:
                raise
            message = f"{error}\n{_since_check(target.name, entry, args)}"
            raise ShapeError(message, error.field, error.path, error.found) from error
        with self._lock:
            self._count += 1
            run_id = f"r{self._count}"
        warnings += output.warnings
        return StageRun(run_id, target.name, stage.name, output, args, warnings, target.definition(stage))

    def _fitting_signature(
        self, target: _Project, stage: Stage, entry: StageLock, passed: list[str]
    ) -> StageDescription:
        """The target's signature as it is now. ContractError if it doesn't take every name in `passed`."""
        live = self._signature(target, stage)
        names = {param.name for param in live.params}
        refused = [] if live.accepts_extra else [name for name in passed if name not in names]
        if refused:
            locked = {param.name for param in entry.params}
            gone = [f"`{name}`" for name in refused if name in locked]
            never = [f"`{name}`" for name in refused if name not in locked]
            what = (
                [f"no longer has {', '.join(gone)}, seen at its check of {entry.checked_at:%Y-%m-%d}"] if gone else []
            )
            what += [f"has no parameter {', '.join(never)}"] if never else []
            raise ContractError(f"{target.name}.{stage.name} {' and '.join(what)}", live.params)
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
            for workers in unused:
                workers.stop()

    def _read(self, name: str, unused: list[_Workers]) -> _Project:
        """Reads the project's files if they changed. Needs the lock."""
        # Only names that are listed: a caller's text never becomes a path.
        paths = {path.stem: path for path in sorted((self.home / "projects").glob("*.toml"))}
        for gone in self._known.keys() - paths.keys():
            self._retire(gone, unused)
        if name not in paths:
            raise NotFoundError("project", name, paths)
        known = self._known.get(name)
        if known is None or known.stamps != (_stamp(paths[name]), known.hooks_stamp()):
            known = self._load(paths[name], unused)
        stamp = _stamp(self._lock_path(name))
        if stamp != known.lock_stamp:
            known = replace(known, lock_stamp=stamp, **self._read_lock(name))
        self._known[name] = known
        return known

    def _load(self, path: Path, unused: list[_Workers]) -> _Project:
        """Reads a manifest and its hooks. The workers stay if nothing they started from has changed."""
        stamp = _stamp(path)  # before reading, so a later edit is seen as one
        try:
            manifest = load_manifest(path)
            hooks_stamp = _stamp(manifest.hooks) if manifest.hooks else None
            hooks = manifest.hooks.read_bytes() if manifest.hooks else b""
        except ManifestError:
            self._retire(path.stem, unused)
            raise
        except OSError as error:
            self._retire(path.stem, unused)
            raise ManifestError([f"{path.name}: hooks: can't be read: {error}"]) from error
        environment = (manifest.python, manifest.root, manifest.env, manifest.hooks, hooks)
        known = self._known.get(path.stem)
        if known and known.workers.environment == environment:
            workers = known.workers
        else:
            self._retire(path.stem, unused)
            workers = _Workers(path.stem, environment)
        return _Project(manifest, hooks, (stamp, hooks_stamp), workers)

    def _retire(self, project: str, unused: list[_Workers]) -> None:
        known = self._known.pop(project, None)
        if known:
            known.workers.retired = True
            if not known.workers.users:
                unused.append(known.workers)

    def _lock_path(self, project: str) -> Path:
        return self.home / "locks" / f"{project}.json"

    def _read_lock(self, project: str) -> dict[str, Any]:
        path = self._lock_path(project)
        try:
            return {"entries": read_lock(path), "lock_problem": ""}
        except (OSError, ValueError) as error:
            return {
                "entries": {},
                "lock_problem": f"the lock {path} can't be read ({' '.join(str(error).split())[:200]})",
            }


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


def _prepare(
    target: _Project,
    where: str,
    steps: list[Stage],
    input: dict[str, Any],
    args: dict[str, dict[str, Any]],
    use_lock: bool = True,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """The input in canonical form and each step's merged args. One error names everything wrong with them."""
    entries = {stage.name: target.checked(stage) if use_lock else None for stage in steps}
    takes = _takes(steps, entries)
    values, problems = _read_input(steps, takes, input)
    merged = {}
    for stage in steps:
        merged[stage.name] = copy.deepcopy({**stage.args, **args.get(stage.name, {})})
        for canonical, parameter in stage.input.items():
            if parameter in merged[stage.name]:
                problems.append(f"`{parameter}` is filled by the input `{canonical}`, so it can't be an arg")
    if problems:
        needs = [f"{name} ({FORMS[name]}{', required' if must else ''})" for name, must in takes.items()]
        raise InputError(f"{where}: {'; '.join(problems)}. It takes {', '.join(needs)}")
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
