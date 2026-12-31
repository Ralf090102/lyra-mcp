"""Runs a project's questions under its baseline and under variants of it, and says what changed.

A right document is one that holds a question's quote. If every row's pipeline has a step that answers, the answers are
kept (`lyra.answers`) until a judge has labelled them (`lyra.judging`). `measure` asks, and `show` makes the comparison
from what there is, just asked or from the disk.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import nullcontext, suppress
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from statistics import fmean, median
from time import monotonic
from typing import Any, Literal

from lyra.answers import BEFORE, Line, Run, Unkept, asking, changed_meanwhile, open_run, plan_run
from lyra.answers import Row as Setting
from lyra.engine import Engine, PipelineRun, Plan, Trial
from lyra.errors import InputError, LyraError, TrialStopped
from lyra.judging import Judging, close_run, open_judging
from lyra.manifest import Manifest, Variant
from lyra.models import KIND_RETURNS
from lyra.questions import Question
from lyra.results import HadFacts, Result, Saved, facts_hash, refuse_partial, saved_names
from lyra.stats import SIGNIFICANT, holm, interval, paired_p, wins_needed

BASELINE = "baseline"
NOW = "now"  # what the baseline is called beside a saved result, which is the row `before`
RIGHT, MADE_UP = "right", "made_up"  # what a judge's labels say, with a verdict
MOST_RUNS = 10  # answers to a question in a row
STEADY = 0.9  # of the answers that are judged twice, how many should get the same label
WORTH = (  # the last run in specs/v4/evidence/judge.md, which a test compares with this
    "how far to trust the judge: checked against labels made by people, Claude Opus 5.6 found something serious made "
    "up in 19 of 30 answers with unsupported words, in 5 of 30 without any, and in 30 of 30 with a wrong number put "
    "in; it called an answer right or not as the person did in 54 of 60"
)
SCORES = "scores."  # before the name of a score, where it stands beside `found` and the like
LOWER = " (lower is better)"  # after the name of such a score, where it is shown
MANY_WARNINGS = 10  # different ones; a target can put a number into each
MUCH_MORE = 2  # times the text that an answer has to read
FEW = 5  # questions, below which the same result says little
NAMED = 5  # questions in a note
SHOWN = 100  # characters of each

Verdict = Literal["better", "worse", "can't tell"]
Progress = Callable[[str, int, int], None]  # the row, how many of its questions are done, and of how many


@dataclass(frozen=True)
class Share:
    """So many questions of so many, and between which shares the true one lies with 95% certainty."""

    count: int
    of: int
    low: float
    high: float


@dataclass(frozen=True)
class Mean:
    value: float
    of: int  # the questions that have the score


@dataclass(frozen=True)
class Case:
    """A question with what happened to it."""

    query: str
    measure: Literal["found", "silent", "facts"]
    why: str = ""  # for one that is missed or lost


@dataclass(frozen=True)
class Difference:
    """One measure of a row against the first row, over the questions that both have."""

    change: float  # the mean of the differences; more is better, unless it is a score of which lower is
    pairs: int
    won: int
    lost: int
    p: float  # corrected for the number of variants asked for
    verdict: Verdict


@dataclass(frozen=True)
class Answers:
    """A row's answers. A question counts once, with the mean over its answers if there are several: then a share has no
    interval. What a judge has to say is None until all answers of the run are judged."""

    count: int
    facts: Share | None = None  # of the questions with facts: at least half of the answers have them all
    right: Share | Mean | None = None  # of the questions with an answer
    made_up: Share | Mean | None = None  # something serious; of all questions, or of those with an answer
    small: int | None = None  # answers that add small things only
    not_there: Share | Mean | None = None  # of the questions without an answer: they say so
    had_facts: dict[str, HadFacts] = field(default_factory=dict, repr=False)  # by the question's key
    values: dict[str, dict[str, float]] = field(default_factory=dict, repr=False)  # of `right` and `made_up`, the same


@dataclass(frozen=True)
class Row:
    """A question set under one setting. A field is None if the pipeline or the questions have nothing for it."""

    name: str
    pipeline: str
    steps: list[str]
    args: dict[str, dict[str, Any]]  # by step, the manifest's included
    env: list[str]  # the names of the environment variables that the manifest and the variant set
    failed: int  # questions that ended in an error; they are in none of the numbers
    error: (
        str | None
    )  # the first one's question, step and text. Without results, that was at the first question, which ended the row
    results: dict[str, Result] = field(repr=False)  # by the question's key
    found: Share | None = None  # of the questions with an answer: a right document came out of the last document step
    silent: Share | None = None  # of those without one: no document came out of it
    found_after: dict[str, int] = field(
        default_factory=dict
    )  # by document step: how many questions had a right document after it
    rank: float | None = None  # the mean of 1/rank of the first right document; 0 where there is none
    documents: float | None = None  # what the last document step returned, on average
    characters: float | None = None
    scores: dict[str, Mean] = field(default_factory=dict)  # of the last evaluate step
    seconds: float | None = None  # the median, without cold calls and answers that were taken over
    missed: list[Case] = field(default_factory=list)
    against: dict[str, Difference] = field(default_factory=dict)  # found, silent, rank, right, made_up, scores.<name>
    won: list[Case] = field(default_factory=list)
    lost: list[Case] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    answers: Answers | None = None  # None if none are kept


@dataclass(frozen=True)
class KeptRun:
    """Where the answers of a comparison are, and how far it has come."""

    id: str
    folder: str
    notes: list[str]  # whether it went on with an earlier run, for above the table
    runs: int  # how often each question is asked
    asked: int  # answers that there are
    of: int
    seconds_each: float | None  # the median of those asked now
    judged: int  # of the answers that need a judge, those judged twice counted twice
    to_judge: int
    waiting: list[int]  # the batches in which some still wait
    users: int  # answers with a label by the user
    page: str | None = None  # the file with the answers that decided, once all are judged


@dataclass(frozen=True)
class Comparison:
    project: str
    pipeline: str
    against: str | None  # the name of the saved result that is the first row, `before`
    at: datetime  # when it began
    commit: str | None  # of the target, then
    answerable: int  # questions asked of each row
    unanswerable: int
    skipped: int  # questions without the reference that a pipeline needs
    rows: list[Row]  # the first is what the others are judged against. None if time was over before the baseline's end
    unfinished: list[str]  # rows that the time or a stop left incomplete
    never_found: list[str]  # questions without a right document after any step of any row
    notes: list[str]
    lower_is_better: list[str] = field(default_factory=list)  # scores
    run: KeptRun | None = None  # None if the pipelines have no step that answers

    @property
    def baseline(self) -> Row:
        """The project as it is, without a variant."""
        return self.rows[0 if self.against is None else 1]


class _OutOfTime(Exception):
    pass


def measure(
    engine: Engine,
    project: str,
    pipeline: str | None,
    variants: Mapping[str, Variant],
    questions: Sequence[Question],
    *,
    before: Saved | None = None,
    save_as: str | None = None,
    runs: int = 1,
    fresh: bool = False,
    restart: bool = False,
    limit_s: float | None = None,
    progress: Progress | None = None,
) -> Comparison:
    """Run every question under the baseline and under each variant. A mistake in any of them is an InputError before
    anything runs. Without a `pipeline`, it is the project's only one with a document step.

    With `before`, the baseline and every variant are judged against that saved result. That, and `restart`, start the
    project's process anew, since one that is running may have code from before a change. With `save_as`, the name that
    the result is to be saved by, it is an InputError if questions that this pipeline can be asked would be left out.

    If every row has a step that answers, each question is asked `runs` times and all answers are kept, so the same
    comparison goes on where this one ends, however it ends. `fresh` leaves older answers aside. The process is started
    anew then too, or an answer of old code could be kept as one of the new.

    After `limit_s` no further question is started. What `progress` raises ends the comparison and is passed on.
    """
    if not 1 <= runs <= MOST_RUNS:
        raise InputError(f"`runs` is {runs}, and a question can be asked 1 to {MOST_RUNS} times in each row")
    stop_at = None if limit_s is None else monotonic() + limit_s
    home, judging, cut_short = engine.home, None, ""
    above: list[str] = []
    with engine.trial(project, restart or before is not None) as trial:
        manifest = trial.manifest
        plans = _plans(trial, pipeline or _only_pipeline(manifest), variants, NOW if before else BASELINE)
        if save_as is not None:
            _refuse_partial(save_as, before, questions, plans)
        both, notes = _on_both_sides(questions, before, home, project)
        asked, more = _fitting(both, plans)
        kept, some = _keeps(plans, runs)
        if kept and before and before.answers and before.answers.runs != runs:
            raise InputError(_not_as_often(before.name, before.answers.runs, runs))
        notes += more + _nobody_can_judge(plans) + some
        about = plan_run(
            home, manifest, trial.hooks, next(iter(plans.values())).pipeline, plans, asked, runs, before, kept
        )
        about = about.model_copy(update={"skipped": len(both) - len(asked), "notes": notes})
        if kept:
            trial.start_anew()
        with asking(home, project) if kept else nullcontext():
            run: Run = Unkept(about)
            if kept:
                run, above = open_run(home, project, about, before, fresh, lambda run: open_judging(run).all_judged)
                run.about = run.about.model_copy(update={"skipped": about.skipped, "notes": notes})
            asker = _Asker(trial, run, stop_at, progress)
            try:
                for name, plan in plans.items():
                    asker.ask(name, plan)
            except _OutOfTime:
                cut_short = (
                    f"{limit_s:g} s were over"
                    if kept
                    else (
                        f"no further question was started after {limit_s} s. `lyra compare` in a terminal has no limit"
                    )
                )
            except TrialStopped:
                cut_short = f"{project} was stopped"
                if not kept and not run.ended(next(iter(plans))):
                    raise TrialStopped(_nothing_to_compare_with(project, asker, None)) from None
            if kept and run.complete:
                judging, more = close_run(home, project, run)
                above += more
            if kept and asker.took:
                above += changed_meanwhile(about, manifest.root, home)
    if not kept and not run.ended(next(iter(plans))):
        raise LyraError(_nothing_to_compare_with(project, asker, limit_s))
    return show(run, judging, manifest, asked, above, cut_short, asker.took)


def show(
    run: Run,
    judging: Judging | None,
    manifest: Manifest,
    questions: Sequence[Question],
    above: Sequence[str] = (),
    cut_short: str = "",
    took: Sequence[float] = (),
) -> Comparison:
    """The comparison that a run holds, as far as it is asked and judged. `manifest` and `questions` are those of now:
    which scores are better low, whether the model may answer without a source, and the questions' facts may have been
    changed since the run without a need to ask again. The run's page is written anew, or deleted if answers wait."""
    about, before = run.about, run.about.before
    now = {question.key: question for question in questions}
    asked = [now.get(question.key, question) for question in run.questions]
    settings = [one for one in about.rows if one.copied or run.ended(one.name)]
    baseline = about.rows[1 if before else 0]
    unfinished = [one.name for one in about.rows if one not in settings]
    notes = list(about.notes)
    rows: list[Row] = []
    never_found: list[str] = []
    lower: list[str] = []
    if baseline in settings:
        own = manifest.answers.without_a_source == "own_knowledge"
        rows = [_row(run, one, asked, judging, own) for one in settings]
        notes = _about_the_judge(run, rows, asked, judging, own) + notes
        if before:
            notes += _gone(run, rows[0], rows[1], asked) + _since(before, rows[1], about.commit)
            notes += _cut_in_two(rows[0], rows[1], asked)
        never_found = _never_found(rows, asked)
        lower, more = _lower_is_better(manifest, about.rows, rows)
        rows = [rows[0], *_judged(rows[0], rows[1:], asked, len(about.rows) - 1, lower)]
        if before is None:
            rows = [rows[0], *(_unchanged(run, rows[0], row) for row in rows[1:])]
    if unfinished:
        notes.append(_unfinished(run, unfinished, cut_short))
    if rows:
        notes += _about_the_set(rows, asked, never_found)
        notes += _each_once([one for line in run.lines.values() if line.row != BEFORE for one in line.warnings]) + more
    done = Comparison(
        project=manifest.name,
        pipeline=baseline.pipeline,
        against=about.against,
        at=about.at,
        commit=about.commit,
        answerable=sum(question.answerable for question in asked),
        unanswerable=sum(not question.answerable for question in asked),
        skipped=about.skipped,
        rows=rows,
        unfinished=unfinished,
        never_found=never_found,
        notes=notes,
        lower_is_better=lower,
        run=_kept_run(run, judging, above, took) if run.kept else None,
    )
    return _with_page(done, run, judging) if run.kept else done


def _with_page(done: Comparison, run: Run, judging: Judging | None) -> Comparison:
    from lyra.page import write_page  # which needs this module

    assert done.run
    if judging and any(row.answers and row.answers.values for row in done.rows):
        try:
            return replace(done, run=replace(done.run, page=str(write_page(done, run, judging))))
        except LyraError as error:
            return replace(done, run=replace(done.run, notes=[*done.run.notes, str(error)]))
    with suppress(OSError):  # somebody has it open, say
        (run.folder / "page.html").unlink()
    return done


def _kept_run(run: Run, judging: Judging | None, above: Sequence[str], took: Sequence[float]) -> KeptRun:
    asked, of = run.there
    return KeptRun(
        id=run.id,
        folder=str(run.folder),
        notes=list(above),
        runs=run.about.runs,
        asked=asked,
        of=of,
        seconds_each=median(took) if took else None,
        judged=judging.done if judging else 0,
        to_judge=judging.asked if judging else 0,
        waiting=judging.left if judging else [],
        users=judging.users if judging else 0,
    )


# --- before anything runs -----------------------------------------------------------------------------------


def _only_pipeline(manifest: Manifest) -> str:
    stages, pipelines = manifest.stages, manifest.pipelines
    fitting = [name for name, one in pipelines.items() if any(_finds(stages[step].kind) for step in one.steps)]
    if len(fitting) == 1:
        return fitting[0]
    if fitting:
        raise InputError(f"several pipelines have a retrieve or rerank step: {', '.join(fitting)}. Name one")
    if pipelines:
        names = ", ".join(pipelines)
        raise InputError(
            f"{manifest.name} has no pipeline with a retrieve or rerank step. There are: {names}. Name one"
        )
    raise InputError(f"{manifest.name} needs a pipeline to compare, and there are none in its manifest")


def _lower_is_better(
    manifest: Manifest, settings: Sequence[Setting], rows: Sequence[Row]
) -> tuple[list[str], list[str]]:
    """The scores of which lower is better, and a note about names that no result has."""
    steps = dict.fromkeys(step for one in settings if not one.copied for step in one.steps)
    stages = [manifest.stages[step] for step in steps if step in manifest.stages]
    named = dict.fromkeys(name for stage in stages for name in stage.lower_is_better)
    had = {name for row in rows for result in row.results.values() for name in result.scores}
    missing = [f"`{name}`" for name in named if name not in had]
    notes = [f"`lower_is_better` names {', '.join(missing)}, and no result has such a score"] if missing else []
    return [name for name in named if name in had], notes


def _finds(kind: str) -> bool:
    return KIND_RETURNS[kind] == "documents"


def _plans(trial: Trial, pipeline: str, variants: Mapping[str, Variant], baseline: str) -> dict[str, Plan]:
    """By row, in the order that they run: a variant with its own environment needs another process."""
    plans, problems = {baseline: _plan(trial, pipeline, Variant())}, []
    for name in sorted(variants, key=lambda name: bool(variants[name].env)):
        try:
            plans[name] = _plan(trial, pipeline, variants[name])
        except InputError as error:
            problems.append(f"variant {name}: {error}")
    if problems:
        raise InputError("\n".join(problems))
    return plans


def _plan(trial: Trial, pipeline: str, variant: Variant) -> Plan:
    plan = trial.plan(pipeline, variant)
    missing = [f"`{name}`" for name, must in plan.inputs.items() if must and name not in ("query", "reference")]
    if missing:
        raise InputError(f"pipeline `{plan.pipeline}` needs {' and '.join(missing)}, which a question doesn't give")
    return plan


def _on_both_sides(
    questions: Sequence[Question], before: Saved | None, home: Path, project: str
) -> tuple[Sequence[Question], list[str]]:
    """The questions that the saved result has too, and a note about the others."""
    if before is None or not questions:
        return questions, []
    both = [question for question in questions if question.key in before.results]
    if not both:
        known = ", ".join(saved_names(home, project))
        raise InputError(f"{before.name!r} has none of the questions that there are now. Known: {known}")
    new, gone = len(questions) - len(both), len(before.results) - len(both)
    left = [f"{_questions(new)} of the set {_are(new)}n't in `{before.name}`"] if new else []
    left += [f"{_questions(gone)} of `{before.name}` {_are(gone)}n't in the set any more"] if gone else []
    return both, [f"{', and '.join(left)}; only the others were compared"] if left else []


def _fitting(questions: Sequence[Question], plans: dict[str, Plan]) -> tuple[list[Question], list[str]]:
    """The questions that every plan can be asked, and a note about the others."""
    if not questions:
        raise InputError("there are no questions to ask")
    needing = next((plan.pipeline for plan in plans.values() if plan.inputs.get("reference")), None)
    fitting = [question for question in questions if question.reference is not None or needing is None]
    if not fitting:
        raise InputError(f"none of the {len(questions)} questions has a `reference`, which `{needing}` needs")
    if skipped := len(questions) - len(fitting):
        return fitting, [f"{_questions(skipped)} skipped for lack of a `reference`, which `{needing}` needs"]
    return fitting, []


def _keeps(plans: Mapping[str, Plan], runs: int) -> tuple[bool, list[str]]:
    """Whether the answers are kept, and a note if only some of the rows have any."""
    without = [name for name, plan in plans.items() if plan.answer_step is None]
    if without and runs > 1:
        raise InputError(
            f"`runs` is for pipelines that answer, and these rows have no step of kind generate: {', '.join(without)}"
        )
    some = [f"no answers were kept, since these rows have none: {', '.join(without)}"] if without else []
    return not without, some if len(without) < len(plans) else []


def _not_as_often(name: str, then: int, runs: int) -> str:
    """The mean of several answers lies nearer to the middle than a single one. So chance alone would look like a change
    if only one side had several."""
    had = f"{then} answer{'s' * (then != 1)}"
    return f"`{name}` has {had} to each question, and this would ask for {runs}. `runs` has to be {then} here too"


def _nobody_can_judge(plans: Mapping[str, Plan]) -> list[str]:
    return list(
        dict.fromkeys(
            f"the answers of {plan.pipeline} can't be judged, since nothing says what the model was given: map documents "
            f"in the input of {plan.answer_step.name}, or output.given"
            for plan in plans.values()
            if plan.answer_step and not plan.says_what_was_given
        )
    )


def _refuse_partial(name: str, before: Saved | None, questions: Sequence[Question], plans: dict[str, Plan]) -> None:
    """InputError if the result to be saved would lack questions that its own pipeline, the baseline's, can be asked."""
    baseline = next(iter(plans))
    own = _fitting(questions, {baseline: plans[baseline]})[0]
    if before:
        refuse_partial(before, name, own)
    if left := len(own) - len(_fitting(questions, plans)[0]):
        needing = [row for row, plan in plans.items() if plan.inputs.get("reference")]
        raise InputError(
            f"`{name}` would lack {left} of the {len(own)} questions: they have no `reference`, which these variants "
            f"need: {', '.join(needing)}. Save `{name}` in a run without them"
        )


# --- running ------------------------------------------------------------------------------------------------


class _Asker:
    """Asks a run's questions, as far as they have no result yet."""

    def __init__(self, trial: Trial, run: Run, stop_at: float | None, progress: Progress | None) -> None:
        self.trial, self.run, self.stop_at, self.progress = trial, run, stop_at, progress
        self.took: list[float] = []
        self.of = len(run.questions) * run.about.runs  # answers in each row
        self._questions = {question.key: question for question in run.questions}
        # By number, the answers of the rows before, which are taken over where nothing has changed for the model.
        self._answered = {number: run.answered(number) for number in range(1, run.about.runs + 1)}

    def ask(self, row: str, plan: Plan) -> None:
        left = self.run.to_ask(row)
        there = self.of - len(left)
        works = there > 0  # once a question has worked, an error is that of its question
        if self.progress and not left:
            self.progress(row, there, self.of)
        for done, (key, number) in enumerate(left, there + 1):
            began = monotonic()
            if self.stop_at is not None and began >= self.stop_at:
                raise _OutOfTime
            question = self._questions[key]
            given = {"query": question.query, "reference": question.reference}
            given = {name: given[name] for name in plan.inputs if given.get(name) is not None}
            run = self.trial.run(plan, given, self._answered[number])
            self._answered[number] |= {step.inputs: step.output for step in run.steps if step.inputs}
            self.took.append(monotonic() - began)
            if run.error and not works and row in (BASELINE, NOW):
                raise run.error.raised or LyraError(run.error.text)
            self._keep(row, plan, question, number, run)
            if self.progress:
                self.progress(row, done, self.of)
            if run.error and not works:  # the others would most likely end the same way
                break
            works = True

    def _keep(self, row: str, plan: Plan, question: Question, number: int, run: PipelineRun) -> None:
        last = plan.answer_step and plan.answer_step.name
        answer = next((step for step in run.steps if step.stage == last), None)
        line = Line(
            row=row,
            question=question.key,
            number=number,
            result=None if run.error else _result(plan, question, run),
            answer=answer.output.answer if answer else None,
            inputs=answer.inputs if answer else "",
            reused=bool(answer and answer.reused),
            warnings=[warning for step in run.steps for warning in step.warnings],
            error=f"{run.failed_step}: {run.error.text}" if run.error else None,
        )
        self.run.write(line, answer.given if answer else None)


def _result(plan: Plan, question: Question, run: PipelineRun) -> Result:
    ranks: dict[str, int | None] = {}
    documents = characters = None
    scores: dict[str, float | None] = {}
    for stage, step in zip(plan.steps, run.steps, strict=True):
        if _finds(stage.kind):
            texts = [document.content for document in step.output.documents or []]
            right = (place for place, text in enumerate(texts, 1) if question.right(text))
            ranks[stage.name] = next(right, None) if question.answerable else None
            documents, characters = len(texts), sum(map(len, texts))
        elif stage.kind == "evaluate":
            scores = step.output.scores or {}
    unlike_others = any(step.output.cold or step.reused for step in run.steps)
    seconds = None if unlike_others else sum(step.output.seconds for step in run.steps)
    return Result(ranks, documents, characters, scores, seconds)


def _nothing_to_compare_with(project: str, asker: _Asker, limit_s: float | None) -> str:
    done = f"{len(asker.took)} of {_questions(asker.of)} of the baseline"
    if limit_s is None:
        return f"{project} was stopped after {done}, so there is nothing to compare with"
    each = f", at about {median(asker.took):.1f} s each" if asker.took else ""
    return (
        f"{limit_s:g} s were enough for {done}{each}, so there is nothing to compare with. `lyra compare {project}` in "
        "a terminal has no limit. Use `stop_project` before it, or both load the models"
    )


def _unfinished(run: Run, rows: list[str], cut_short: str) -> str:
    if run.kept:
        done, of = run.there
        return f"{cut_short} after {done} of {of} answers. They are kept, and the same comparison goes on from there"
    return f"{', '.join(rows)}: not finished, since {cut_short}"


# --- the numbers of a row -----------------------------------------------------------------------------------


def _row(run: Run, setting: Setting, questions: list[Question], judging: Judging | None, own: bool) -> Row:
    """What a row of a run has come to. A question of which an answer ended in an error counts as failed: the others
    alone could be the easier ones."""
    results: dict[str, Result] = {}
    failed: list[tuple[Question, Line]] = []
    if setting.copied:
        assert run.about.before
        results = {question.key: run.about.before.results[question.key] for question in questions}
    else:
        for question in questions:
            lines = run.answers(setting.name, question.key)
            if wrong := next((line for line in lines if line.result is None), None):
                failed.append((question, wrong))
            elif lines:
                results[question.key] = _together([line.result for line in lines if line.result])
    row = Row(
        name=setting.name,
        pipeline=setting.pipeline,
        steps=setting.steps,
        args=setting.args,
        env=setting.env,
        failed=len(failed),
        error=f"{_named([failed[0][0].query])}: {failed[0][1].error}" if failed else None,
        results=results,
    )
    if run.kept or setting.copied:  # a saved result knows of its facts, also if nothing answers any more
        row = replace(
            row, answers=_answers(run, setting, [one for one in questions if one.key in results], judging, own)
        )
    return _counted(row, questions)


def _together(results: list[Result]) -> Result:
    """Of several answers to a question: the documents of the first, and the means of the scores."""
    first = results[0]
    if len(results) == 1:
        return first
    names = dict.fromkeys(name for one in results for name in one.scores)
    scores = {name: _mean(one.scores.get(name) for one in results) for name in names}
    return replace(
        first, scores=scores, seconds=next((one.seconds for one in results if one.seconds is not None), None)
    )


def _answers(
    run: Run, setting: Setting, questions: list[Question], judging: Judging | None, own: bool
) -> Answers | None:
    """None if there are none, as in a saved result whose answers are gone and that knows nothing of facts."""
    lines = {
        question.key: [one for one in run.answers(setting.name, question.key) if one.answer is not None]
        for question in questions
    }
    count = sum(map(len, lines.values()))
    had_facts = {}
    for question in filter(lambda one: one.facts, questions):
        have = [question.has_facts(line.answer or "") for line in lines[question.key]]
        then = run.about.before.facts.get(question.key) if setting.copied and run.about.before else None
        if have:
            had_facts[question.key] = HadFacts(had=2 * sum(have) >= len(have), of=facts_hash(question))
        elif then and then.of == facts_hash(question):
            had_facts[question.key] = then
    if not count and not had_facts:
        return None
    answers = Answers(count, _share({key: float(one.had) for key, one in had_facts.items()}), had_facts=had_facts)
    if judging is None or not judging.all_judged:
        return answers
    values: dict[str, dict[str, float]] = {RIGHT: {}, MADE_UP: {}, "not_there": {}}
    small = 0
    for question in questions:
        found = [judging.label(line) for line in lines[question.key] if line.given is not None]
        labels = [one.label for one in found if one]
        if not labels or len(labels) < len(lines[question.key]):
            continue  # nobody knows what the model was given
        small += sum(bool(label.additions) and not label.serious for label in labels)
        values[RIGHT if question.answerable else "not_there"][question.key] = fmean(
            label.does == (RIGHT if question.answerable else "not_there") for label in labels
        )
        if question.answerable or not own:
            values[MADE_UP][question.key] = fmean(label.serious for label in labels)
    if not any(values.values()):
        return answers

    def share(values: dict[str, float]) -> Share | Mean | None:
        return _share(values) if run.about.runs == 1 or not values else Mean(fmean(values.values()), len(values))

    return replace(
        answers,
        right=share(values[RIGHT]),
        made_up=share(values[MADE_UP]),
        small=small,
        not_there=share(values["not_there"]),
        values={measured: values[measured] for measured in (RIGHT, MADE_UP)},
    )


def _counted(row: Row, questions: list[Question]) -> Row:
    """The row with everything that follows from its results."""
    values = _values(row, questions)
    last = list(row.results.values())
    after: dict[str, int] = {}
    for result in last:
        for step, rank in result.ranks.items():
            after[step] = after.get(step, 0) + (rank is not None)
    pairs = [(question, row.results[question.key]) for question in questions if question.key in row.results]
    return replace(
        row,
        found=_share(values.get("found")),
        silent=_share(values.get("silent")),
        found_after=after,
        rank=_mean(values.get("rank", {}).values()),
        documents=_mean(result.documents for result in last),
        characters=_mean(result.characters for result in last),
        scores={
            measured.removeprefix(SCORES): Mean(fmean(of.values()), len(of))
            for measured, of in values.items()
            if measured.startswith(SCORES)
        },
        seconds=median(warm) if (warm := [one.seconds for one in last if one.seconds is not None]) else None,
        missed=[
            case
            for question, result in pairs
            for case in (_missed(question, result), _without_facts(row, question))
            if case is not None
        ],
    )


def _values(row: Row, questions: Iterable[Question]) -> dict[str, dict[str, float]]:
    """By measure, the value of each question that has one, by its key. More is better, but for what is made up and for
    scores of which lower is."""
    values: dict[str, dict[str, float]] = {"found": {}, "silent": {}, "rank": {}}
    values |= row.answers.values if row.answers else {}
    for question in questions:
        result = row.results.get(question.key)
        if result is None:
            continue
        if result.documents is not None and question.answerable:
            rank = list(result.ranks.values())[-1]
            values["found"][question.key] = float(rank is not None)
            values["rank"][question.key] = 1 / rank if rank else 0.0
        elif result.documents is not None:
            values["silent"][question.key] = float(result.documents == 0)
        for name, score in result.scores.items():
            if score is not None:
                values.setdefault(SCORES + name, {})[question.key] = score
    return {measured: of for measured, of in values.items() if of}


def _share(values: dict[str, float] | None) -> Share | None:
    if not values:
        return None
    count = round(sum(values.values()))
    return Share(count, len(values), *interval(count, len(values)))


def _mean(values: Iterable[float | None]) -> float | None:
    numbers = [value for value in values if value is not None]
    return fmean(numbers) if numbers else None


def _missed(question: Question, result: Result) -> Case | None:
    if result.documents is None:
        return None
    if not question.answerable:
        return Case(question.query, "silent", "not silent") if result.documents else None
    steps = list(result.ranks)
    after = [number for number, rank in enumerate(result.ranks.values(), 1) if rank is not None]
    if not after:
        return Case(question.query, "found", f"{steps[0]} never found it")
    return None if after[-1] == len(steps) else Case(question.query, "found", f"dropped by {steps[after[-1]]}")


def _without_facts(row: Row, question: Question) -> Case | None:
    had = row.answers and row.answers.had_facts.get(question.key)
    return Case(question.query, "facts", "the answer lacks its facts") if had and not had.had else None


# --- against the first row ----------------------------------------------------------------------------------


def _judged(
    first: Row, others: list[Row], questions: list[Question], tests: int, lower_is_better: Sequence[str]
) -> list[Row]:
    """The other rows with their verdicts. `tests` is how many were asked for, those that failed included."""
    base = _values(first, questions)
    values = {row.name: _values(row, questions) for row in others}
    against: dict[str, dict[str, Difference]] = {row.name: {} for row in others}
    for measured, before in base.items():
        differences = {
            name: [now[measured][key] - before[key] for key in before if key in now[measured]]
            for name, now in values.items()
            if measured in now
        }
        ps = holm([paired_p(one) for one in differences.values()], tests) if differences else []
        for (name, one), p in zip(differences.items(), ps, strict=True):
            lower = measured == MADE_UP or (
                measured.startswith(SCORES) and measured.removeprefix(SCORES) in lower_is_better
            )
            against[name][measured] = _difference(one, p, lower)
    return [_against(first, row, against[row.name], questions, tests) for row in others]


def _difference(differences: list[float], p: float, lower_is_better: bool) -> Difference:
    change = fmean(differences) if differences else 0.0
    verdict: Verdict = "can't tell" if p > SIGNIFICANT else "better" if (change > 0) != lower_is_better else "worse"
    more, less = sum(one > 0 for one in differences), sum(one < 0 for one in differences)
    won, lost = (less, more) if lower_is_better else (more, less)
    return Difference(change, len(differences), won, lost, p, verdict)


def _against(first: Row, row: Row, against: dict[str, Difference], questions: list[Question], tests: int) -> Row:
    won, lost = [], []
    for question in questions:
        before, now = first.results.get(question.key), row.results.get(question.key)
        if before is None or now is None:
            continue
        if before.documents is not None and now.documents is not None:
            missed_before, missed = _missed(question, before), _missed(question, now)
            if missed_before and not missed:
                won.append(replace(missed_before, why=""))
            elif missed and not missed_before:
                lost.append(missed if question.answerable else replace(missed, why="no longer silent"))
        if all(one.answers and question.key in one.answers.had_facts for one in (first, row)):
            lacked, lacks = _without_facts(first, question), _without_facts(row, question)
            if lacked and not lacks:
                won.append(replace(lacked, why=""))
            elif lacks and not lacked:
                lost.append(lacks)
    notes = _too_few(against, tests) + _left_out(first, row, against, questions) + _much_more(first, row, against)
    notes += _two_ways(against)
    return replace(row, against=against, won=won, lost=lost, notes=notes)


# --- notes --------------------------------------------------------------------------------------------------


def _questions(number: int) -> str:
    return f"{number} question{'s' * (number != 1)}"


def _are(number: int) -> str:
    return "is" if number == 1 else "are"


def _named(queries: list[str]) -> str:
    """Some of them, for the end of a note."""
    cut = [query if len(query) <= SHOWN else query[:SHOWN] + "\u2026" for query in queries[:NAMED]]
    more = f" and {len(queries) - NAMED} more" if len(queries) > NAMED else ""
    return ", ".join(f'"{query}"' for query in cut) + more


def _gone(run: Run, before: Row, now: Row, questions: list[Question]) -> list[str]:
    """What can't be judged any more."""
    had, has = _values(before, questions), _values(now, questions)
    if not had:
        answers = [line for line in run.lines.values() if line.row == BEFORE and line.given is not None]
        if answers or (before.answers and before.answers.had_facts):
            return []
        return ["there is nothing to judge by: `before` has neither a document step nor a score"]
    # Questions that only ended in an error are reported as that.
    gone = [
        f"`{name.removeprefix(SCORES)}`"
        for name, of in had.items()
        if name not in has and of.keys() & now.results.keys()
    ]
    facts, facts_now = (one.answers.had_facts if one.answers else {} for one in (before, now))
    gone += ["`facts`"] if facts.keys() & now.results.keys() and not facts_now else []
    return [f"`now` has no {', '.join(gone)}, which `before` has"] if gone else []


def _since(before: Saved, now: Row, commit: str | None) -> list[str]:
    """What is known to differ from the saved result."""
    pairs = [
        ("commit", before.commit or "unknown", commit or "unknown"),
        ("steps", ", ".join(before.steps), ", ".join(now.steps)),
    ]
    for step in filter(before.args.__contains__, now.args):
        old, new = before.args[step], now.args[step]
        for name in {**old, **new}:
            then, today = (repr(args[name]) if name in args else "not set" for args in (old, new))
            pairs.append((f"{step}.{name}", then, today))
    pairs.append(("environment", ", ".join(before.env) or "nothing", ", ".join(now.env) or "nothing"))
    return [f"{what}: {then} then, {today} now" for what, then, today in pairs if then != today]


def _cut_in_two(before: Row, now: Row, questions: list[Question]) -> list[str]:
    gone = []
    for question in questions:
        then, today = before.results[question.key], now.results.get(question.key)
        found_then = question.answerable and then.ranks and not _missed(question, then)
        if found_then and today and today.ranks and not any(today.ranks.values()):
            gone.append(question.query)
    if not gone:
        return []
    return [
        f"{_questions(len(gone))} that `before` found {'has' if len(gone) == 1 else 'have'} no right document after any "
        "step now. After another chunking the quote may be cut in two: then the passage is still there, and the quote "
        f"has to be shorter. {_named(gone)}"
    ]


def _too_few(against: dict[str, Difference], tests: int) -> list[str]:
    notes = []
    for measured in ("found", "silent", RIGHT, MADE_UP):
        one = against.get(measured)
        if one and one.verdict == "can't tell" and bool(one.won) != bool(one.lost):
            changed, how = one.won or one.lost, "won" if one.won else "lost"
            how = f"all {how}" if changed > 1 else f"and was {how}"
            needed = wins_needed(tests)
            only = (
                f", and only {one.pairs} {'was' if one.pairs == 1 else 'were'} compared" if one.pairs < needed else ""
            )
            notes.append(f"{measured}: {_questions(changed)} changed, {how}; it takes {needed} for a verdict{only}")
    return notes


def _unchanged(run: Run, first: Row, row: Row) -> Row:
    """With a note if the setting made no difference at all, which is most likely a mistake."""

    def seen(row: Row, key: str) -> Any:  # a step may have another name
        result = row.results[key]
        answers = [line.answer for line in run.answers(row.name, key)]
        return list(result.ranks.values()), result.documents, result.characters, result.scores, answers

    if len(row.results) < FEW or row.results.keys() != first.results.keys():
        return row  # with other keys, one of them failed where the other didn't
    if any(seen(first, key) != seen(row, key) for key in row.results):
        return row
    same = f"it gave the same result as {first.name} for all {len(row.results)} questions"
    return replace(row, notes=[*row.notes, f"{same}. Its settings may be the project's own by now"])


def _two_ways(against: dict[str, Difference]) -> list[str]:
    verdicts = {against[measured].verdict for measured in (RIGHT, MADE_UP) if measured in against}
    if verdicts != {"better", "worse"}:
        return []
    return [
        f"right is {against[RIGHT].verdict} and made up is {against[MADE_UP].verdict}: which counts more is for you to say"
    ]


def _about_the_judge(
    run: Run, rows: list[Row], questions: list[Question], judging: Judging | None, own: bool
) -> list[str]:
    """What there is to know about the labels, once all of them are there."""
    before, notes = run.about.before, []
    if before and run.kept and not any(line.row == BEFORE for line in run.lines.values()):
        notes.append(f"`{before.name}` has no answers here, so right and made up have no verdict")
    if judging is None or not judging.all_judged or not any(row.answers and row.answers.values for row in rows):
        return notes
    same, twice = judging.agreement
    if twice:
        told = f"the judge gave the same label twice for {same} of {twice}"
        steady = same >= STEADY * twice
        notes.append(told if steady else f"careful: {told}, so the verdicts on the answers may not hold")
    notes += judging.doubts()
    if judging.asked:
        notes.append(WORTH)
    if judging.users:
        notes.append(
            f"{judging.users} of the labels {_are(judging.users)} the user's own, and count more than the judge's"
        )
    if own:
        notes.append(
            "made up is of the questions with an answer only, since the manifest says `without_a_source = "
            '"own_knowledge"`'
        )
    unexpected = [
        question.query
        for question in questions
        if not question.answerable
        and any(
            (label := judging.label(line)) and line.given is not None and label.label.does == RIGHT
            for row in rows
            for line in run.answers(row.name, question.key)
        )
    ]
    if unexpected:
        notes.append(
            f"{_questions(len(unexpected))} without an answer {_are(len(unexpected))} answered right from what the model "
            f"was given, so the set may lack a quote there. {_named(unexpected)}"
        )
    return notes


def _left_out(first: Row, row: Row, against: dict[str, Difference], questions: list[Question]) -> list[str]:
    if not row.results:
        return []
    both = first.results.keys() & row.results.keys()
    notes = []
    if errors := len(questions) - len(both):
        who = "it" if errors == 1 else "they"
        notes.append(
            f"{_questions(errors)} {_are(errors)} left out of the comparison, since {who} ended in an error on one side"
        )
    for measured, one in against.items():
        if measured.startswith(SCORES) and (missing := len(both) - one.pairs):
            what = f"{_questions(missing)} {_are(missing)} left out of the comparison, since one side has no such score"
            notes.append(f"{measured.removeprefix(SCORES)}: {what}")
    return notes


def _much_more(first: Row, row: Row, against: dict[str, Difference]) -> list[str]:
    better = "found" in against and against["found"].verdict == "better"
    if not better or not first.characters or not row.characters or row.characters <= MUCH_MORE * first.characters:
        return []
    now, before = round(row.characters), round(first.characters)
    return [f"an answer would have to read {now} characters per question instead of {before}"]


def _never_found(rows: list[Row], questions: list[Question]) -> list[str]:
    never = []
    for question in questions:
        ranks = [row.results[question.key].ranks for row in rows if question.key in row.results]
        places = [place for steps in ranks for place in steps.values()]
        if question.answerable and places and not any(places):
            never.append(question.query)
    return never


def _about_the_set(rows: list[Row], questions: list[Question], never_found: list[str]) -> list[str]:
    notes = []
    if never_found:
        notes.append(
            f"{_questions(len(never_found))} had no right document after any step of any row: the quote may be wrong, or "
            f"cut in two by the chunking, or none of these settings finds it. {_named(never_found)}"
        )
    if rows[0].found_after and all(question.answerable for question in questions):
        notes.append("there is no question without an answer, so a setting that returns more can't look worse here")
    return notes


def _each_once(warnings: list[str]) -> list[str]:
    different = list(dict.fromkeys(warnings))
    more = len(different) - MANY_WARNINGS
    return different[:MANY_WARNINGS] + ([f"{more} more warnings like these"] if more > 0 else [])
