"""What the MCP tools return. A field that has nothing to say is left out, so that results stay short."""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from lyra.engine import PipelineRun, ProjectStatus, StageRun, StageView
from lyra.lock import LockStatus
from lyra.models import Document, StageKind
from lyra.runtime.connector import State


ARG_CHARS = 200  # of a text in `args`; the rest is cut


def _unset(value: Any) -> bool:
    return value is None


def _empty(value: Any) -> bool:
    return not value


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- list_projects --------------------------------------------------------------------------------------------


class ProjectInfo(_Model):
    name: str
    worker: State | Literal["none"] = Field(
        description="the project's process: `busy` while a call runs, `none` if every stage asks a service, which Lyra "
        "doesn't start and hasn't looked at"
    )
    stages: list[str] = Field(default=[], exclude_if=_empty, description="`name: kind (lock status)`")
    pipelines: list[str] = Field(default=[], exclude_if=_empty, description="`name: steps (input it takes)`")
    problems: list[str] = Field(
        default=[], exclude_if=_empty, description="what is wrong with the manifest; the project can't run until fixed"
    )
    warnings: list[str] = Field(default=[], exclude_if=_empty)

    @classmethod
    def of(cls, project: ProjectStatus) -> ProjectInfo:
        info = cls(name=project.name, worker=project.state, problems=project.problems, warnings=project.warnings)
        if project.manifest:
            stages, pipelines = project.manifest.stages, project.manifest.pipelines
            if all(stage.url for stage in stages.values()):
                info.worker = "none"
            for name, stage in stages.items():
                info.stages.append(f"{name}: {stage.kind}{' over HTTP' if stage.url else ''} ({project.locks[name]})")
            for name, pipeline in pipelines.items():
                takes = [given if must else f"optional {given}" for given, must in project.inputs[name].items()]
                info.pipelines.append(f"{name}: {' > '.join(pipeline.steps)} (input: {', '.join(takes)})")
            info.warnings += project.manifest.notes
        return info


class ProjectList(_Model):
    projects: list[ProjectInfo]
    advice: str | None = Field(default=None, exclude_if=_unset, description="what to do when no project can be used")


# --- describe_stage -------------------------------------------------------------------------------------------


class Parameter(_Model):
    name: str
    type: str | None = Field(default=None, exclude_if=_unset)
    default: Any = Field(default=None, exclude_if=_unset, description="left out when it is null or there is none")
    required: bool = Field(default=False, exclude_if=_empty)


class StageInfo(_Model):
    project: str
    stage: str
    kind: StageKind
    call: str | None = Field(default=None, exclude_if=_unset, description="the function it runs")
    url: str | None = Field(default=None, exclude_if=_unset, description="the service it asks")
    headers: list[str] = Field(default=[], exclude_if=_empty, description="names only")
    input: dict[str, str] = Field(description="what `input` takes -> the target's own parameter")
    args: dict[str, Any] = Field(description="set by the manifest; a run's `args` go over them")
    parameters: list[Parameter] = Field(description="what `args` can set")
    doc: str | None = Field(default=None, exclude_if=_unset, description="the function's own docstring")
    any_parameter: bool = Field(default=False, exclude_if=_empty, description="`args` may hold other names too")
    lock: LockStatus = Field(description="whether `lyra check` has proved the stage as it is now")
    checked_on: str | None = Field(default=None, exclude_if=_unset)
    warnings: list[str] = Field(default=[], exclude_if=_empty)

    @classmethod
    def of(cls, view: StageView) -> StageInfo:
        stage = view.config
        return cls(
            project=view.project,
            stage=stage.name,
            kind=stage.kind,
            call=stage.call,
            url=stage.url,
            headers=list(stage.headers),
            input=stage.input,
            args=stage.args,
            parameters=[Parameter(**param.model_dump(exclude={"bound_to"})) for param in view.tunable],
            doc=view.description.doc,
            any_parameter=view.description.accepts_extra,
            lock=view.status,
            checked_on=f"{view.checked_at:%Y-%m-%d}" if view.checked_at else None,
            warnings=view.warnings,
        )


# --- run_stage and run_pipeline -------------------------------------------------------------------------------


class DocumentScore(_Model):
    id: str
    score: float | None = Field(default=None, exclude_if=_unset)


class DocumentText(DocumentScore):
    """As `input` takes it, unless it is truncated."""

    content: str
    metadata: dict[str, Any] = Field(default={}, exclude_if=_empty)
    truncated: bool = Field(default=False, exclude_if=_empty, description="`content` or a metadata value was cut")
    length: int | None = Field(default=None, exclude_if=_unset, description="of the whole content")
    metadata_lengths: dict[str, int] = Field(
        default={}, exclude_if=_empty, description="of the metadata values that were cut, a nested one as JSON text"
    )

    @classmethod
    def of(cls, document: Document, max_chars: int) -> DocumentText:
        shown = cls(**document.model_dump())
        for name, value in document.metadata.items():
            text = json.dumps(value, ensure_ascii=False) if isinstance(value, dict | list) else value
            if isinstance(text, str) and 0 < max_chars < len(text):  # a number is never cut: it would be another one
                shown.metadata[name], shown.metadata_lengths[name] = text[:max_chars], len(text)
        if shown.metadata_lengths or 0 < max_chars < len(shown.content):
            shown.truncated, shown.length = True, len(shown.content)
            shown.content = shown.content[:max_chars]
        return shown


class _Step(_Model):
    run_id: str = Field(description="for `documents_from`")
    stage: str
    args: dict[str, Any] = Field(
        default={}, exclude_if=_empty, description="as used: the manifest's, with the run's over them; long text is cut"
    )
    documents_in: int | None = Field(default=None, exclude_if=_unset, description="how many documents it was given")
    seconds: float
    cold: bool = Field(description="the stage's first success in this worker, so the time includes loading")
    answer: str | None = Field(default=None, exclude_if=_unset)
    truncated: bool = Field(default=False, exclude_if=_empty, description="`answer` was cut")
    length: int | None = Field(default=None, exclude_if=_unset, description="of the whole answer")
    scores: dict[str, float | None] | None = Field(default=None, exclude_if=_unset)
    warnings: list[str] = Field(default=[], exclude_if=_empty)


def _brief(value: Any) -> Any:
    """With long texts cut, and marked by the last character."""
    if isinstance(value, dict):
        return {name: _brief(item) for name, item in value.items()}
    if isinstance(value, list):
        return [_brief(item) for item in value]
    return value[:ARG_CHARS] + "…" if isinstance(value, str) and len(value) > ARG_CHARS else value


def _step(run: StageRun, max_chars: int) -> dict[str, Any]:
    output, answer = run.output, run.output.answer
    cut = answer is not None and 0 < max_chars < len(answer)
    return {
        "run_id": run.run_id,
        "stage": run.stage,
        "args": _brief(run.args),
        "documents_in": run.documents_in,
        "seconds": round(output.seconds, 3),
        "cold": output.cold,
        "answer": answer[:max_chars] if answer and cut else answer,
        "truncated": cut,
        "length": len(answer) if answer and cut else None,
        "scores": output.scores,
        "warnings": run.warnings,
    }


class StageResult(_Step):
    documents: list[DocumentText] | None = Field(default=None, exclude_if=_unset)

    @classmethod
    def of(cls, run: StageRun, max_chars: int) -> StageResult:
        found = run.output.documents
        documents = None if found is None else [DocumentText.of(document, max_chars) for document in found]
        return cls(**_step(run, max_chars), documents=documents)


class EarlierStep(_Step):
    documents: list[DocumentScore] | None = Field(default=None, exclude_if=_unset, description="without their text")

    @classmethod
    def of(cls, run: StageRun, max_chars: int) -> EarlierStep:
        found = run.output.documents
        documents = None if found is None else [DocumentScore(id=one.id, score=one.score) for one in found]
        return cls(**_step(run, max_chars), documents=documents)


class PipelineResult(_Model):
    status: Literal["ok", "failed"]
    failed_step: str | None = Field(default=None, exclude_if=_unset)
    error: str | None = Field(default=None, exclude_if=_unset)
    result: StageResult | None = Field(default=None, exclude_if=_unset, description="the last step that finished")
    earlier_steps: list[EarlierStep] = Field(default=[], exclude_if=_empty)

    @classmethod
    def of(cls, run: PipelineRun, max_chars: int) -> PipelineResult:
        return cls(
            status=run.status,
            failed_step=run.failed_step,
            error=f"{run.error.type}: {run.error.text}" if run.error else None,
            result=StageResult.of(run.steps[-1], max_chars) if run.steps else None,
            earlier_steps=[EarlierStep.of(step, max_chars) for step in run.steps[:-1]],
        )


# --- stop_project ---------------------------------------------------------------------------------------------


class Stopped(_Model):
    project: str
    was_running: bool
