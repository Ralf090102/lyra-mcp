"""Runs a project's questions under its baseline and under variants of it, and says what changed.

A right document is one that holds a question's quote. What is kept of an answer is numbers only.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from statistics import fmean, median
from time import monotonic
from typing import Any, Literal

from lyra.engine import Engine, PipelineRun, Plan, Trial
from lyra.errors import InputError, LyraError, ManifestError, TrialStopped
from lyra.lock import target_commit
from lyra.manifest import Manifest, Variant
from lyra.models import KIND_RETURNS, StageOutput
from lyra.questions import Question
from lyra.results import Result, Saved, refuse_partial, saved_names
from lyra.stats import SIGNIFICANT, holm, interval, paired_p, wins_needed

BASELINE = "baseline"
BEFORE, NOW = "before", "now"  # a saved result, and what the baseline is called beside it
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
    measure: Literal["found", "silent"]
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
    against: dict[str, Difference] = field(default_factory=dict)  # found, silent, rank, scores.<name>
    won: list[Case] = field(default_factory=list)
    lost: list[Case] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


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
    rows: list[Row]  # the first is what the others are judged against
    unfinished: list[str]  # rows that the time or a stop left incomplete
    never_found: list[str]  # questions without a right document after any step of any row
    notes: list[str]
    lower_is_better: list[str] = field(default_factory=list)  # scores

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
    fresh: bool = False,
    limit_s: float | None = None,
    progress: Progress | None = None,
) -> Comparison:
    """Run every question under the baseline and under each variant. A mistake in any of them is an InputError before
    anything runs. Without a `pipeline`, it is the project's only one with a document step.

    With `before`, the baseline and every variant are judged against that saved result. That, and `fresh`, start the
    project's process anew, since one that is running may have code from before a change. With `save_as`, the name that
    the result is to be saved by, it is an InputError if questions that this pipeline can be asked would be left out.

    After `limit_s` no further question is started. What `progress` raises ends the comparison and is passed on.
    """
    stop_at = None if limit_s is None else monotonic() + limit_s
    stopped = False
    with engine.trial(project, fresh or before is not None) as trial:
        manifest = _manifest(engine, project)
        plans = _plans(trial, pipeline or _only_pipeline(manifest), variants, NOW if before else BASELINE)
        if save_as is not None:
            _refuse_partial(save_as, before, questions, plans)
        questions, notes = _on_both_sides(questions, before, engine.home, project)
        asked, more = _fitting(questions, plans)
        notes += more + _nobody_can_judge(plans)
        at, commit = datetime.now(UTC).replace(microsecond=0), target_commit(manifest.root)
        running = [_Running(name, plan) for name, plan in plans.items()]
        answered: dict[str, StageOutput] = {}
        try:
            for one in running:
                one.ask(trial, asked, answered, stop_at, progress)
        except _OutOfTime:
            pass
        except TrialStopped:
            stopped = True
    if not running[0].complete:
        raise _nothing_to_compare_with(project, running[0], len(asked), None if stopped else limit_s)
    rows = [one.row(asked) for one in running if one.complete]
    if before:
        rows.insert(0, _saved_row(before, asked))
        notes += _gone(rows[0], rows[1], asked) + _since(before, rows[1], commit) + _cut_in_two(rows[0], rows[1], asked)
    unfinished = [one.name for one in running if not one.complete]
    if unfinished:
        time = f"no further question was started after {limit_s} s. `lyra compare` in a terminal has no limit"
        notes.append(f"{', '.join(unfinished)}: not finished, since {f'{project} was stopped' if stopped else time}")
    never_found = _never_found(rows, asked)
    notes += _about_the_set(rows, asked, never_found)
    notes += _each_once([warning for one in running for warning in one.warnings])
    lower, more = _lower_is_better(plans, rows)
    notes += more
    judged = _judged(rows[0], rows[1:], asked, len(variants) + (before is not None), lower)
    if before is None:
        answering = {name for name, plan in plans.items() if any(stage.kind == "generate" for stage in plan.steps)}
        judged = [row if row.name in answering else _unchanged(rows[0], row) for row in judged]
    return Comparison(
        project=project,
        pipeline=running[0].plan.pipeline,
        against=before.name if before else None,
        at=at,
        commit=commit,
        answerable=sum(question.answerable for question in asked),
        unanswerable=sum(not question.answerable for question in asked),
        skipped=len(questions) - len(asked),
        rows=[rows[0], *judged],
        unfinished=unfinished,
        never_found=never_found,
        notes=notes,
        lower_is_better=lower,
    )


# --- before anything runs -----------------------------------------------------------------------------------


def _manifest(engine: Engine, project: str) -> Manifest:
    status = next(one for one in engine.projects() if one.name == project)
    if status.manifest is None:  # it has been edited just now
        raise ManifestError(status.problems)
    return status.manifest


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


def _lower_is_better(plans: Mapping[str, Plan], rows: Sequence[Row]) -> tuple[list[str], list[str]]:
    """The scores of which lower is better, and a note about names that no result has."""
    named = dict.fromkeys(name for plan in plans.values() for stage in plan.steps for name in stage.lower_is_better)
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


class _Running:
    """A row while its questions are asked."""

    def __init__(self, name: str, plan: Plan) -> None:
        self.name, self.plan = name, plan
        self.results: dict[str, Result] = {}
        self.failed, self.error = 0, ""
        self.warnings: list[str] = []
        self.took: list[float] = []
        self.complete = False

    def ask(
        self,
        trial: Trial,
        questions: list[Question],
        answered: dict[str, StageOutput],
        stop_at: float | None,
        progress: Progress | None,
    ) -> None:
        """`answered` holds the answers of the rows before, which are taken over where nothing has changed for the
        model. This row's are added."""
        for question in questions:
            began = monotonic()
            if stop_at is not None and began >= stop_at:
                raise _OutOfTime
            given = {"query": question.query, "reference": question.reference}
            given = {name: given[name] for name in self.plan.inputs if given.get(name) is not None}
            run = trial.run(self.plan, given, answered)
            answered |= {step.inputs: step.output for step in run.steps if step.inputs}
            self.took.append(monotonic() - began)
            self.warnings += [warning for step in run.steps for warning in step.warnings]
            if run.error:
                if self.name in (BASELINE, NOW) and len(self.took) == 1:
                    raise run.error.raised or LyraError(run.error.text)
                self.failed += 1
                self.error = self.error or f"{_named([question.query])}: {run.failed_step}: {run.error.text}"
            else:
                self.results[question.key] = _result(self.plan, question, run)
            if progress:
                progress(self.name, len(self.took), len(questions))
            if not self.results:  # an error at the first question: the others would most likely end the same way
                break
        self.complete = True

    def row(self, questions: list[Question]) -> Row:
        row = Row(
            name=self.name,
            pipeline=self.plan.pipeline,
            steps=[stage.name for stage in self.plan.steps],
            args=self.plan.args,
            env=sorted(self.plan.env),
            failed=self.failed,
            error=self.error or None,
            results=self.results,
        )
        return _counted(row, questions)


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


def _nothing_to_compare_with(project: str, baseline: _Running, of: int, limit_s: float | None) -> LyraError:
    done = f"{len(baseline.took)} of {_questions(of)} of the baseline"
    if limit_s is None:
        return TrialStopped(f"{project} was stopped after {done}, so there is nothing to compare with")
    each = f", at about {median(baseline.took):.1f} s each" if baseline.took else ""
    return LyraError(
        f"{limit_s:g} s were enough for {done}{each}, so there is nothing to compare with. `lyra compare {project}` in "
        "a terminal has no limit. Use `stop_project` before it, or both load the models"
    )


# --- the numbers of a row -----------------------------------------------------------------------------------


def _counted(row: Row, questions: list[Question]) -> Row:
    """The row with everything that follows from its results."""
    values = _values(row.results, questions)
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
        missed=[case for question, result in pairs if (case := _missed(question, result))],
    )


def _saved_row(before: Saved, questions: list[Question]) -> Row:
    row = Row(
        name=BEFORE,
        pipeline=before.pipeline,
        steps=before.steps,
        args=before.args,
        env=before.env,
        failed=0,
        error=None,
        results={question.key: before.results[question.key] for question in questions},
    )
    return _counted(row, questions)


def _values(results: dict[str, Result], questions: Iterable[Question]) -> dict[str, dict[str, float]]:
    """By measure, the value of each question that has one, by its key. More is better, unless it is a score of which
    lower is."""
    values: dict[str, dict[str, float]] = {"found": {}, "silent": {}, "rank": {}}
    for question in questions:
        result = results.get(question.key)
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


# --- against the first row ----------------------------------------------------------------------------------


def _judged(
    first: Row, others: list[Row], questions: list[Question], tests: int, lower_is_better: Sequence[str]
) -> list[Row]:
    """The other rows with their verdicts. `tests` is how many were asked for, those that failed included."""
    base = _values(first.results, questions)
    values = {row.name: _values(row.results, questions) for row in others}
    against: dict[str, dict[str, Difference]] = {row.name: {} for row in others}
    for measured, before in base.items():
        differences = {
            name: [now[measured][key] - before[key] for key in before if key in now[measured]]
            for name, now in values.items()
            if measured in now
        }
        ps = holm([paired_p(one) for one in differences.values()], tests) if differences else []
        for (name, one), p in zip(differences.items(), ps, strict=True):
            lower = measured.removeprefix(SCORES) in lower_is_better and measured.startswith(SCORES)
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
        if before is None or now is None or before.documents is None or now.documents is None:
            continue
        missed_before, missed = _missed(question, before), _missed(question, now)
        if missed_before and not missed:
            won.append(replace(missed_before, why=""))
        elif missed and not missed_before:
            lost.append(missed if question.answerable else replace(missed, why="no longer silent"))
    notes = _too_few(against, tests) + _left_out(first, row, against, questions) + _much_more(first, row, against)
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


def _gone(before: Row, now: Row, questions: list[Question]) -> list[str]:
    """What can't be judged any more."""
    had, has = _values(before.results, questions), _values(now.results, questions)
    if not had:
        return ["there is nothing to judge by: `before` has neither a document step nor a score"]
    # Questions that only ended in an error are reported as that.
    gone = [
        f"`{name.removeprefix(SCORES)}`"
        for name, of in had.items()
        if name not in has and of.keys() & now.results.keys()
    ]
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
    for measured in ("found", "silent"):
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


def _unchanged(first: Row, row: Row) -> Row:
    """With a note if the setting made no difference at all, which is most likely a mistake."""

    def seen(result: Result) -> Any:  # a step may have another name
        return list(result.ranks.values()), result.documents, result.characters, result.scores

    if len(row.results) < FEW or row.results.keys() != first.results.keys():
        return row  # with other keys, one of them failed where the other didn't
    if any(seen(first.results[key]) != seen(result) for key, result in row.results.items()):
        return row
    same = f"it gave the same result as {first.name} for all {len(row.results)} questions"
    return replace(row, notes=[*row.notes, f"{same}. Its settings may be the project's own by now"])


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
