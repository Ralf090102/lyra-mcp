"""A project's manifest: which RAG to wrap, and how its functions map onto Lyra's stages.

Everything that can be checked without running the target is checked here, and every mistake is reported at once.
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from lyra.errors import ManifestError, NotFoundError
from lyra.models import KIND_INPUTS, KIND_RETURNS, Mapping, StageKind
from lyra.worker.shape import to_json_safe

NAME = re.compile(r"[a-z0-9][a-z0-9_-]*\Z")
HOOKS_MODULE = "hooks"
TAKEN = ("baseline", "before", "now")  # what a comparison calls its own sides
Seconds = Annotated[float, Field(gt=0)]


class Stage(BaseModel):
    """One function or URL of the target, as a stage of a known kind."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    kind: StageKind
    call: str | None = None
    url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    input: dict[str, str]  # canonical name -> the target's parameter
    args: dict[str, Any] = Field(default_factory=dict)
    timeout_s: Seconds = 60
    cold_timeout_s: Seconds = 300
    output: Mapping = Field(default_factory=Mapping)
    lower_is_better: list[str] = Field(default_factory=list)  # of its scores

    @property
    def uses_hooks(self) -> bool:
        return self.call is not None and self.call.partition(":")[0] == HOOKS_MODULE


class Pipeline(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    steps: Annotated[list[str], Field(min_length=1)]


class Variant(BaseModel):
    """What to change for a comparison. An empty one is the project as it is."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    pipeline: str | None = None  # in place of the one that is compared
    args: dict[str, dict[str, Any]] = Field(default_factory=dict)  # by stage, over the manifest's
    env: dict[str, str] = Field(default_factory=dict)  # over the manifest's


class Check(BaseModel):
    """What `lyra check` sends."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    query: str | None = None
    reference: str | None = None
    answer: str | None = None
    documents: list[str] = Field(default_factory=list)


class Answers(BaseModel):
    """What `lyra compare` expects of the answers."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # What the model is to do with a question that the documents don't answer.
    without_a_source: Literal["say_so", "own_knowledge"] = "say_so"


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    path: Path
    root: Path | None = None  # None only when every stage has a `url`
    python: Path | None = None
    hooks: Path | None = None
    idle_timeout_s: Annotated[float, Field(ge=0)] = 900
    env: dict[str, str] = Field(default_factory=dict)
    stages: dict[str, Stage]
    pipelines: dict[str, Pipeline] = Field(default_factory=dict)
    variants: dict[str, Variant] = Field(default_factory=dict)
    check: Check = Field(default_factory=Check)
    answers: Answers = Field(default_factory=Answers)
    notes: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class BrokenManifest:
    name: str
    path: Path
    problems: list[str] = field(default_factory=list)


def lyra_home() -> Path:
    home = os.environ.get("LYRA_HOME")
    return Path(os.path.abspath(Path(home).expanduser())) if home else Path.home() / ".lyra"


def split_call(call: str) -> tuple[str, list[tuple[str, bool]]]:
    """`pkg.mod:Class().method` as its module and its parts, each with whether it is called."""
    module, colon, path = call.partition(":")
    if not colon or not path:
        raise ValueError("must look like `package.module:function` or `package.module:Class().method`")
    if not all(part.isidentifier() for part in module.split(".")):
        raise ValueError(f"{module!r} can't be imported by name; load it in a hook instead")
    parts = [(part.removesuffix("()"), part.endswith("()")) for part in path.split(".")]
    if not all(name.isidentifier() for name, _ in parts):
        raise ValueError(f"{path!r} may hold only names, dots and `()`; anything else goes in a hook")
    if parts[-1][1]:
        raise ValueError("Lyra does the last call itself; write it without the last `()`")
    return module, parts


def _url_problem(url: str) -> str | None:
    try:
        parts = urlsplit(url)
        usable = parts.scheme in ("http", "https") and bool(parts.hostname) and parts.port != 0
    except ValueError:  # brackets or a port that can't be read
        usable = False
    if not usable:
        return "must be an http:// or https:// address"
    if "@" in parts.netloc:
        return "can't hold a user name or password; send them in `headers`, with the secret as ${VARIABLE}"
    return None


class _File(BaseModel):
    """The top level of the file, before its parts are read."""

    model_config = ConfigDict(extra="forbid")

    schema_: Annotated[int, Field(alias="schema", ge=1, le=1)]
    name: str
    root: str | None = None
    python: str | None = None
    hooks: str | None = None
    idle_timeout_s: Annotated[float, Field(ge=0)] = 900
    env: dict[str, str] = Field(default_factory=dict)
    stages: dict[str, Any] = Field(default_factory=dict)
    pipelines: dict[str, Any] = Field(default_factory=dict)
    variants: dict[str, Any] = Field(default_factory=dict)
    check: Any = Field(default_factory=dict)
    answers: Any = Field(default_factory=dict)


class _Reader:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.problems: list[str] = []

    def say(self, key: str, problem: str) -> None:
        self.problems.append(f"{self.path.name}: {key}: {problem}" if key else f"{self.path.name}: {problem}")

    def parse[T: BaseModel](self, model: type[T], data: Any, key: str = "") -> T | None:
        try:
            return model.model_validate(data)
        except ValidationError as error:
            for problem in error.errors():
                where = ".".join([key, *map(str, problem["loc"])] if key else list(map(str, problem["loc"])))
                what = "unknown key" if problem["type"] == "extra_forbidden" else problem["msg"]
                self.say(where, what)
            return None

    def stage(self, name: str, data: Any, has_hooks: bool) -> Stage | None:
        key = f"stages.{name}"
        if not isinstance(data, dict):
            self.say(key, "must be a table")
            return None
        if not NAME.match(name):
            self.say(key, "stage names use lower-case letters, digits, `-` and `_`")
        call, url, given = data.get("call"), data.get("url"), data.get("input")
        if (call is None) == (url is None):
            self.say(key, "needs either `call` or `url`, and not both")
        if isinstance(call, str):
            try:
                module, _ = split_call(call)
                if module == HOOKS_MODULE and not has_hooks:
                    self.say(f"{key}.call", "uses `hooks:`, but the manifest names no `hooks` file")
            except ValueError as problem:
                self.say(f"{key}.call", str(problem))
        if isinstance(url, str) and (wrong := _url_problem(url)):
            self.say(f"{key}.url", wrong)
        if "headers" in data and url is None:
            self.say(f"{key}.headers", "only a stage with a `url` has headers")
        accepted = KIND_INPUTS.get(str(data.get("kind")))
        if isinstance(given, dict) and accepted:
            for canonical in given:
                if canonical not in accepted:
                    self.say(f"{key}.input.{canonical}", f"a {data['kind']} stage takes {', '.join(accepted)}")
            for canonical, required in accepted.items():
                if required and canonical not in given:
                    self.say(f"{key}.input", f"`{canonical}` must be mapped to one of the target's parameters")
        if isinstance(given, dict):
            targets = [str(target) for target in given.values()]
            for target in sorted({target for target in targets if targets.count(target) > 1}):
                self.say(f"{key}.input", f"both of two inputs can't go to `{target}`")
            for argument in data.get("args", {}) if isinstance(data.get("args"), dict) else {}:
                if argument in targets:
                    self.say(f"{key}.args.{argument}", "already filled by `input`")
        self.lower_is_better(f"{key}.lower_is_better", data)
        output, kind = data.get("output"), str(data.get("kind"))
        if isinstance(output, dict) and "given" in output and kind in KIND_INPUTS and kind != "generate":
            self.say(f"{key}.output.given", "only a generate stage has a model that is given something")
        read = {**data, "name": name}
        if isinstance(data.get("args"), dict):
            read["args"] = to_json_safe(data["args"])
        return self.parse(Stage, read, key)

    def lower_is_better(self, key: str, data: dict[str, Any]) -> None:
        names, kind = data.get("lower_is_better"), str(data.get("kind"))
        if names is not None and kind in KIND_INPUTS and kind != "evaluate":
            self.say(key, "only an evaluate stage has scores")
        elif names == []:
            self.say(key, "names no score")
        elif isinstance(names, list):
            for name in dict.fromkeys(name for name in names if isinstance(name, str) and names.count(name) > 1):
                self.say(key, f"{name!r} is listed twice")

    def location(self, file: _File, needed: bool) -> tuple[Path | None, Path | None, Path | None]:
        """root, python and hooks. Checked only when some stage runs Python."""
        if not needed:
            return None, None, None
        root = python = hooks = None
        if file.root is None:
            self.say("root", "is needed, since a stage has a `call`")
        else:
            root = Path(file.root).expanduser()
            if not root.is_absolute():
                self.say("root", "must be an absolute path")
            elif not root.is_dir():
                self.say("root", f"no such folder: {root}")
        if file.python is not None:
            python = Path(file.python).expanduser()
            if not python.is_absolute() or not python.is_file():
                self.say("python", f"no such file: {python}" if python.is_absolute() else "must be an absolute path")
        elif root is not None and root.is_dir():
            python = root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            if not python.is_file():
                self.say("python", f"not set, and the target has no {python}")
        if file.hooks is not None:
            hooks = self.path.parent / file.hooks
            if not hooks.is_file():
                self.say("hooks", f"no such file: {hooks}")
        return root, python, hooks

    def pipeline(self, name: str, data: Any, stages: dict[str, Any]) -> Pipeline | None:
        key = f"pipelines.{name}"
        if not NAME.match(name):
            self.say(key, "pipeline names use lower-case letters, digits, `-` and `_`")
        pipeline = self.parse(Pipeline, data, key)
        for step in dict.fromkeys(pipeline.steps if pipeline else []):
            if step not in stages:
                self.say(f"{key}.steps", f"there is no stage {step!r}. Known: {', '.join(stages) or 'none'}")
            if pipeline and pipeline.steps.count(step) > 1:
                self.say(f"{key}.steps", f"{step!r} is listed twice")
        return pipeline

    def variant(self, name: str, data: Any, stages: dict[str, Any], pipelines: dict[str, Any]) -> Variant | None:
        key = f"variants.{name}"
        if not isinstance(data, dict):
            self.say(key, "must be a table")
            return None
        if name in TAKEN:
            self.say(key, "this name has a meaning of its own in a comparison; use another")
        elif not NAME.match(name):
            self.say(key, "variant names use lower-case letters, digits, `-` and `_`")
        pipeline, args, env = data.get("pipeline"), data.get("args"), data.get("env")
        changed = any(args.values()) if isinstance(args, dict) else args
        if not (pipeline or changed or env):
            self.say(key, "changes nothing. It needs `pipeline`, `args` or `env`")
        if isinstance(pipeline, str) and pipeline not in pipelines:
            known = ", ".join(pipelines) or "none"
            self.say(f"{key}.pipeline", f"there is no pipeline {pipeline!r}. Known: {known}")
        for stage, given in args.items() if isinstance(args, dict) else ():
            if stage not in stages:
                self.say(f"{key}.args.{stage}", f"there is no such stage. Known: {', '.join(stages) or 'none'}")
                continue
            filled = stages[stage].get("input") if isinstance(stages[stage], dict) else None
            for argument in given if isinstance(given, dict) else ():
                if isinstance(filled, dict) and argument in filled.values():
                    self.say(f"{key}.args.{stage}.{argument}", "already filled by `input`")
        if env and not _runs_python(stages):
            self.say(f"{key}.env", "no stage has a `call`, so there is no process that could get it")
        return self.parse(Variant, {**data, "args": to_json_safe(args)} if isinstance(args, dict) else data, key)


def _runs_python(stages: dict[str, Any]) -> bool:
    return any(isinstance(stage, dict) and "call" in stage for stage in stages.values())


def _notes(stages: dict[str, Stage], pipelines: dict[str, Pipeline]) -> list[str]:
    notes = []
    for name, pipeline in pipelines.items():
        retrieved = False
        for step in pipeline.steps:
            stage = stages[step]
            if retrieved and "documents" in KIND_INPUTS[stage.kind] and "documents" not in stage.input:
                notes.append(
                    f"pipeline {name!r}: {step!r} maps no `documents`, so it ignores the ones retrieved before it"
                )
            retrieved = retrieved or KIND_RETURNS[stage.kind] == "documents"
    return notes


def load_manifest(path: Path) -> Manifest:
    """Read and check one manifest. Raises ManifestError with every problem found."""
    reader = _Reader(path)
    try:
        data = tomllib.loads(path.read_bytes().decode("utf-8-sig"))
    except OSError as error:
        raise ManifestError([f"{path.name}: can't be read: {error}"]) from error
    except (ValueError, RecursionError) as error:  # not UTF-8, not TOML, or nested too deep
        raise ManifestError([f"{path.name}: isn't valid TOML: {error}"]) from error

    file = reader.parse(_File, data)
    raw_stages = data.get("stages") if isinstance(data.get("stages"), dict) else {}
    raw_pipelines = data.get("pipelines") if isinstance(data.get("pipelines"), dict) else {}
    raw_variants = data.get("variants") if isinstance(data.get("variants"), dict) else {}
    assert isinstance(raw_stages, dict) and isinstance(raw_pipelines, dict) and isinstance(raw_variants, dict)
    if not raw_stages:
        reader.say("stages", "at least one is needed")
    if file and file.name != path.stem:
        reader.say("name", f"is {file.name!r}, but the file is {path.name!r}; they have to match")
    if file and not NAME.match(file.name):
        reader.say("name", "use lower-case letters, digits, `-` and `_`")

    stages = {name: reader.stage(name, stage, "hooks" in data) for name, stage in raw_stages.items()}
    root, python, hooks = reader.location(file, _runs_python(raw_stages)) if file else (None, None, None)
    pipelines = {name: reader.pipeline(name, pipeline, raw_stages) for name, pipeline in raw_pipelines.items()}
    variants = {
        name: reader.variant(name, variant, raw_stages, raw_pipelines) for name, variant in raw_variants.items()
    }
    check = reader.parse(Check, data.get("check", {}), "check")
    answers = reader.parse(Answers, data.get("answers", {}), "answers")

    if reader.problems or file is None or check is None or answers is None:
        raise ManifestError(reader.problems)
    good_stages = {name: stage for name, stage in stages.items() if stage}
    good_pipelines = {name: pipeline for name, pipeline in pipelines.items() if pipeline}
    return Manifest(
        name=file.name,
        path=path,
        root=root,
        python=python,
        hooks=hooks,
        idle_timeout_s=file.idle_timeout_s,
        env=file.env,
        stages=good_stages,
        pipelines=good_pipelines,
        variants={name: variant for name, variant in variants.items() if variant},
        check=check,
        answers=answers,
        notes=_notes(good_stages, good_pipelines),
    )


def load_all(home: Path) -> list[Manifest | BrokenManifest]:
    """Every project of a Lyra home, by name. A broken manifest doesn't stop the others."""
    projects: list[Manifest | BrokenManifest] = []
    for path in sorted((home / "projects").glob("*.toml")):
        try:
            projects.append(load_manifest(path))
        except ManifestError as error:
            projects.append(BrokenManifest(path.stem, path, error.problems))
    return projects


def pipeline_inputs(manifest: Manifest, name: str) -> tuple[list[str], list[str]]:
    """What the caller of a pipeline gives: required and optional canonical inputs."""
    if name not in manifest.pipelines:
        raise NotFoundError("pipeline", name, sorted(manifest.pipelines))
    supplied: set[str] = set()
    needed: dict[str, bool] = {}
    for step in manifest.pipelines[name].steps:
        stage = manifest.stages[step]
        for canonical, required in KIND_INPUTS[stage.kind].items():
            if canonical in stage.input and canonical not in supplied:
                needed[canonical] = needed.get(canonical, False) or required
        supplied.add(KIND_RETURNS[stage.kind])
    return [name for name, must in needed.items() if must], [name for name, must in needed.items() if not must]
