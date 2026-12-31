"""What the MCP tools return. A field that has nothing to say is left out, so that results stay short."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

import pydantic_core
from pydantic import BaseModel, ConfigDict, Field

from lyra.engine import PipelineRun, ProjectStatus, StageRun, StageView
from lyra.judging import Addition, Does, Label, Labelled, Shown
from lyra.lock import LockStatus
from lyra.measure import LOWER, SCORES, Case, Comparison, Difference, KeptRun, Mean, Row, Share
from lyra.models import Document, StageKind
from lyra.questions import QuestionError, questions_path, read_questions
from lyra.report import counts
from lyra.runtime.connector import State

ARG_CHARS = 200  # of a text in `args`; the rest is cut
QUERY_CHARS = 100  # of a question in a list
NOTE_CHARS = 500  # of an error or a note in a comparison
LISTED = 10  # questions in a list
COMPARED_CHARS = 8000  # of a whole comparison, with shorter lists if it takes them
JUDGE_THEM = (
    "Judge them now, without asking. Best in fresh agents that haven't seen this result or the settings: give each the "
    "project's name and a few of the batch numbers, and tell them to use next_answers and judge_answers only. After "
    "that, call compare as before, but without `save` and `fresh`: it asks nothing again and has the verdicts."
)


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
    variants: list[str] = Field(default=[], exclude_if=_empty, description="changes that `compare` can measure")
    questions: str | None = Field(default=None, exclude_if=_unset, description="how many `compare` asks")
    warnings: list[str] = Field(default=[], exclude_if=_empty)

    @classmethod
    def of(cls, project: ProjectStatus, home: Path) -> ProjectInfo:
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
            info.variants = list(project.manifest.variants)
            info.warnings += project.manifest.notes
        path = questions_path(home, project.name)
        try:
            questions = read_questions(path)
        except QuestionError as error:
            first, *others = error.problems
            more = f" and {len(others)} more. `lyra check {project.name}` lists them" if others else ""
            info.warnings.append(f"no question can be asked: {path}: {first.removeprefix(f'{path.name}: ')}{more}")
        else:
            without = sum(not question.answerable for question in questions)
            info.questions = f"{len(questions)} ({without} without an answer)" if questions else None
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
    given: list[str] | None = Field(
        default=None, exclude_if=_unset, description="the text the model had in front of it, where the manifest says so"
    )
    given_lengths: list[int] = Field(
        default=[], exclude_if=_empty, description="of the whole texts in `given`, if one was cut"
    )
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
    output, answer, given = run.output, run.output.answer, run.output.given
    cut = answer is not None and 0 < max_chars < len(answer)
    given_cut = any(0 < max_chars < len(text) for text in given or [])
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
        "given": [text[:max_chars] for text in given] if given and given_cut else given,
        "given_lengths": [len(text) for text in given] if given and given_cut else [],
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


# --- compare and add_questions --------------------------------------------------------------------------------


class RowInfo(_Model):
    """The questions under one setting."""

    name: str
    pipeline: str | None = Field(default=None, exclude_if=_unset, description="if it isn't the first row's")
    args: dict[str, dict[str, Any]] = Field(
        default={}, exclude_if=_empty, description="by step: all of the first row's, and what the others have instead"
    )
    found: str | None = Field(
        default=None,
        exclude_if=_unset,
        description="questions with an answer that had a right document after the last document step, and between which "
        "shares the true one lies with 95% certainty",
    )
    found_after: dict[str, int] = Field(default={}, exclude_if=_empty, description="the same after each document step")
    silent: str | None = Field(
        default=None, exclude_if=_unset, description="questions without an answer that got no document, which is right"
    )
    rank: float | None = Field(
        default=None, exclude_if=_unset, description="the mean of 1/place of the first right document, 0 without one"
    )
    documents: float | None = Field(default=None, exclude_if=_unset, description="per question")
    characters: int | None = Field(default=None, exclude_if=_unset, description="in them: what an answer has to read")
    facts: str | None = Field(
        default=None, exclude_if=_unset, description="questions with facts whose answers have them all"
    )
    right: str | None = Field(
        default=None, exclude_if=_unset, description="questions with an answer that got it, by the judge's labels"
    )
    made_up: str | None = Field(
        default=None,
        exclude_if=_unset,
        description="questions whose answers add something serious that the model wasn't given, so fewer is better",
    )
    small: int | None = Field(
        default=None, exclude_if=_unset, description="answers that only add things which don't matter"
    )
    not_there: str | None = Field(
        default=None, exclude_if=_unset, description="questions without an answer whose answers say so, which is right"
    )
    scores: dict[str, float] = Field(
        default={}, exclude_if=_empty, description="the means; higher is read as better unless it says otherwise"
    )
    scored: dict[str, int] = Field(
        default={}, exclude_if=_empty, description="how many questions have a score that not all of them have"
    )
    seconds: float | None = Field(default=None, exclude_if=_unset, description="the median")
    failed: int = Field(default=0, exclude_if=_empty, description="questions that ended in an error; not counted above")
    error: str | None = Field(default=None, exclude_if=_unset, description="the first one's")
    verdicts: dict[str, str] = Field(
        default={}, exclude_if=_empty, description="against the first row, with p corrected for the number of variants"
    )
    won: list[str] = Field(default=[], exclude_if=_empty, description="questions that only this row gets right")
    lost: dict[str, list[str]] = Field(
        default={}, exclude_if=_empty, description="questions that only the first row gets right, by what went wrong"
    )
    missed: dict[str, list[str]] = Field(default={}, exclude_if=_empty, description="by what went wrong")
    more: dict[str, int] = Field(default={}, exclude_if=_empty, description="how many questions a list leaves out")
    notes: list[str] = Field(default=[], exclude_if=_empty)

    @classmethod
    def of(
        cls, row: Row, first: Row, missed: Sequence[Case], lower_is_better: Sequence[str], listed: int, chars: int
    ) -> RowInfo:
        lists = {"won": row.won, "lost": row.lost, "missed": missed}
        called = {name: name + LOWER * (name in lower_is_better) for name in row.scores}
        answers = row.answers
        return cls(
            name=row.name,
            pipeline=row.pipeline if row.pipeline != first.pipeline else None,
            args=_brief(_changed({} if row is first else first.args, row.args)),
            found=_share(row.found),
            found_after=row.found_after,
            silent=_share(row.silent),
            rank=_short(row.rank),
            documents=_short(row.documents),
            characters=None if row.characters is None else round(row.characters),
            facts=_share(answers.facts) if answers else None,
            right=_share(answers.right) if answers else None,
            made_up=_share(answers.made_up) if answers else None,
            small=answers.small if answers else None,
            not_there=_share(answers.not_there) if answers else None,
            scores={called[name]: _short(mean.value) for name, mean in row.scores.items()},
            scored={called[name]: mean.of for name, mean in row.scores.items() if mean.of < len(row.results)},
            seconds=_short(row.seconds),
            failed=row.failed,
            error=_cut(row.error, max(chars, 2 * QUERY_CHARS)) if row.error else None,  # it begins with the question
            verdicts={
                called[name.removeprefix(SCORES)] if name.startswith(SCORES) else name: _verdict(name, one)
                for name, one in row.against.items()
            },
            won=[_cut(case.query, QUERY_CHARS) for case in row.won[:listed]],
            lost=_by_reason(row.lost[:listed]),
            missed=_by_reason(missed[:listed]),
            more={name: len(cases) - listed for name, cases in lists.items() if len(cases) > listed},
            notes=[_cut(note, chars) for note in row.notes],
        )


class Waiting(_Model):
    """Answers without a label. As long as there are any, `right` and `made_up` are left out."""

    waiting: int
    batches: str = Field(description="the numbers of those that still have some, for `next_answers`")
    next: str = Field(description="what to do now")

    @classmethod
    def of(cls, run: KeptRun) -> Waiting | None:
        if not run.waiting:
            return None
        return cls(waiting=run.to_judge - run.judged, batches=spans(run.waiting), next=JUDGE_THEM)


class Unfinished(_Model):
    rows: list[str] = Field(description="that were cut short and left out")
    asked: int | None = Field(default=None, exclude_if=_unset, description="answers that there are, which are kept")
    of: int | None = Field(default=None, exclude_if=_unset)
    seconds_each: float | None = Field(default=None, exclude_if=_unset)

    @classmethod
    def of_run(cls, rows: list[str], run: KeptRun | None) -> Unfinished | None:
        if not rows:
            return None
        if run is None:
            return cls(rows=rows)
        return cls(rows=rows, asked=run.asked, of=run.of, seconds_each=_short(run.seconds_each))


class Compared(_Model):
    project: str
    pipeline: str
    against: str | None = Field(default=None, exclude_if=_unset, description="the saved result in the row `before`")
    questions: int = Field(description="asked of each row")
    without_an_answer: int = Field(description="of these")
    answers: Waiting | None = Field(default=None, exclude_if=_unset)
    unfinished: Unfinished | None = Field(default=None, exclude_if=_unset)
    rows: list[RowInfo] = Field(
        default=[], exclude_if=_empty, description="the others are judged against the first, and need it"
    )
    page: str | None = Field(
        default=None, exclude_if=_unset, description="a file for the user: the answers that decided, side by side"
    )
    saved: str | None = Field(default=None, exclude_if=_unset, description="the name that this result now has")
    notes: list[str] = Field(default=[], exclude_if=_empty)

    @classmethod
    def of(cls, done: Comparison, saved: str | None = None, notes: Sequence[str] = ()) -> Compared:
        """With every list shortened alike until the whole is short enough, to one question at the least. If that isn't
        enough, errors and notes are cut shorter too."""
        run, alone = done.run, len(done.rows) == (1 if done.against is None else 2)
        notes = (*notes, *(run.notes if run else ()), *done.notes)
        result = None
        for listed, chars in [*((listed, NOTE_CHARS) for listed in range(LISTED, 0, -1)), (1, 200), (1, 100)]:
            result = cls(
                project=done.project,
                pipeline=done.pipeline,
                against=done.against,
                questions=done.answerable + done.unanswerable,
                without_an_answer=done.unanswerable,
                answers=Waiting.of(run) if run else None,
                unfinished=Unfinished.of_run(done.unfinished, run),
                rows=[
                    RowInfo.of(
                        row,
                        done.rows[0],
                        row.missed if alone and row is done.baseline else [],
                        done.lower_is_better,
                        listed,
                        chars,
                    )
                    for row in done.rows
                ],
                page=run.page if run else None,
                saved=saved,
                notes=[_cut(note, chars) for note in notes],
            )
            if len(pydantic_core.to_json(result.model_dump(), indent=2).decode()) <= COMPARED_CHARS:  # as it is sent
                break
        assert result
        return result


def _cut(text: str, chars: int) -> str:
    return text if len(text) <= chars else text[:chars] + "\u2026"


def _share(share: Share | Mean | None) -> str | None:
    if share is None:
        return None
    if isinstance(share, Mean):  # of several answers to each question
        return f"{share.value * 100:.0f}% of {share.of}"
    return f"{share.count} of {share.of} ({share.low * 100:.0f}-{share.high * 100:.0f}%)"


def spans(numbers: Sequence[int]) -> str:
    """`1-3, 5`"""
    found: list[list[int]] = []
    for number in numbers:
        if found and number == found[-1][-1] + 1:
            found[-1][1:] = [number]
        else:
            found.append([number])
    return ", ".join("-".join(map(str, span)) for span in found)


def _short[T: (float, float | None)](value: T) -> T:
    return value if value is None else float(f"{value:.4g}")


def _verdict(measured: str, one: Difference) -> str:
    return f"{one.verdict}: {counts(measured, one) or f'{one.change:+.3g}'}, p = {one.p:.3g}"


def _by_reason(cases: Sequence[Case]) -> dict[str, list[str]]:
    reasons: dict[str, list[str]] = {}
    for case in cases:
        reasons.setdefault(case.why, []).append(_cut(case.query, QUERY_CHARS))
    return reasons


def _changed(before: dict[str, dict[str, Any]], now: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    changed = {
        step: {name: value for name, value in args.items() if step not in before or before[step].get(name) != value}
        for step, args in now.items()
    }
    return {step: args for step, args in changed.items() if args}


class NewQuestion(_Model):
    query: str = Field(description="as the user would ask it, not in the passage's words")
    expect: list[str] = Field(
        description="quotes from the source document, each from a passage that answers it; one that is found is enough. "
        "Empty: nothing in the data answers it"
    )
    reference: str | None = Field(default=None, description="the right answer, for an evaluate stage that takes one")
    facts: list[str] = Field(
        default=[],
        description="words or numbers that every right answer has, whatever its wording, so that answers can be checked "
        "without a judge. As short as they can be: `49`, not `49 euros a month`",
    )


class QuestionSet(_Model):
    project: str
    questions: int = Field(description="in the set now")
    without_an_answer: int = Field(description="of these")


# --- next_answers and judge_answers ---------------------------------------------------------------------------


class AnswerText(_Model):
    id: str = Field(description="for its label")
    answer: str


class AnswersToJudge(_Model):
    """A question with what was answered. Nothing here says which setting that comes from."""

    question: str
    expected: list[str] = Field(description="the documents' own words that answer it; none if they don't")
    answers: list[AnswerText]
    given: str = Field(description="what the model had in front of it")
    part: str | None = Field(default=None, exclude_if=_unset, description="if the texts are too long for one result")
    code: str | None = Field(default=None, exclude_if=_unset, description="of this part, for `parts` in the label")

    @classmethod
    def of(cls, shown: Shown) -> AnswersToJudge:
        part = (
            f"{shown.part} of {shown.parts}. Get the others by `item` and `part`, and give the codes of all in the "
            "label's `parts`"
        )
        return cls(
            question=shown.question,
            expected=shown.expected,
            answers=[AnswerText(id=one.id, answer=one.answer) for one in shown.answers],
            given=shown.given,
            part=part if shown.parts > 1 else None,
            code=shown.code or None,
        )


class AddedWords(_Model):
    words: str = Field(description="the shortest piece of the answer that holds the fact, sign by sign")
    serious: bool = Field(description="whether it could change what somebody does or believes about what they asked")


class AnswerLabel(_Model):
    id: str
    does: Does
    words: str = Field(
        default="", description="the answer's own words that say it, for `right` and `not_there`; none for `wrong`"
    )
    additions: list[AddedWords] = Field(default=[], description="each fact in the answer that `given` doesn't state")
    parts: list[str] = Field(
        default=[],
        description="for texts that came in parts only: the `code` of every part, which shows they were read",
    )

    @property
    def label(self) -> Label:
        additions = [Addition(words=one.words, serious=one.serious) for one in self.additions]
        return Label(id=self.id, does=self.does, words=self.words, additions=additions, parts=self.parts)


class GivenLabel(_Model):
    id: str
    by: Literal["judge", "user", "lyra"]
    does: str
    words: str = Field(default="", exclude_if=_empty)
    additions: list[AddedWords] = Field(default=[], exclude_if=_empty)

    @classmethod
    def of(cls, found: Labelled | None) -> GivenLabel | None:
        if found is None:
            return None
        additions = [AddedWords(words=one.words, serious=one.serious) for one in found.label.additions]
        return cls(id=found.id, by=found.by, does=found.label.does, words=found.label.words, additions=additions)


class NextAnswers(_Model):
    project: str
    rules: str | None = Field(default=None, exclude_if=_unset, description="for every label")
    batch: int | None = Field(default=None, exclude_if=_unset)
    items: list[AnswersToJudge] = Field(default=[], exclude_if=_empty)
    label: GivenLabel | None = Field(default=None, exclude_if=_unset, description="what the item is labelled now")
    waiting: int = Field(default=0, exclude_if=_empty, description="answers without a label, in all batches")
    batches: str = Field(default="", exclude_if=_empty, description="the numbers of those that have some")
    notes: list[str] = Field(default=[], exclude_if=_empty)


class Judged(_Model):
    project: str
    labelled: int = Field(description="by this call")
    left_out: list[str] = Field(
        default=[], exclude_if=_empty, description="had a label before this call, and the first one counts"
    )
    waiting: int = Field(default=0, exclude_if=_empty, description="answers that still have no label")
    batches: str = Field(default="", exclude_if=_empty, description="the numbers of those that have some")
    comparison: Compared | None = Field(default=None, exclude_if=_unset, description="once all are labelled")


# --- stop_project ---------------------------------------------------------------------------------------------


class Stopped(_Model):
    project: str
    was_running: bool
