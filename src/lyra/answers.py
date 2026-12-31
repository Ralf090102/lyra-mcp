"""The answers of comparisons, kept on the user's machine: `<home>/answers/<project>/<id>/`.

They hold texts of the project's documents, so only the user can open the folder. `run.json` is written once, when a run
begins: what is asked, and a fingerprint of all that the answers depend on. The other files only grow, line by line, so
a run that was stopped anywhere can go on. What the numbers mean is `measure`'s to say.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import secrets
import shutil
import string
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from functools import partial
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from lyra.errors import InputError, LyraError
from lyra.git import uncommitted
from lyra.lock import HeldError, held, patiently, replace_file, target_commit
from lyra.manifest import Manifest
from lyra.models import StageOutput
from lyra.questions import Question
from lyra.results import RUN_ID, Result, Saved, load, saved_names

if TYPE_CHECKING:
    from lyra.engine import Plan

SCHEMA = 1
BEFORE = "before"  # the row whose answers are those of a saved result
LAST = "last"  # the file with the id of the run that a comparison opened last
NAMED = 5  # files in a note
ID_TIME = "%Y%m%d-%H%M%S"  # the form of `RUN_ID`, before the letters
WAIT_S = 1.0  # for another process to let go of the project's questions


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True)


class Line(_Model):
    """One answer, or why there is none."""

    row: str
    question: str  # its key
    number: int  # from 1, where each question is asked several times
    result: Result | None = None  # None if it ended in an error
    answer: str | None = None  # there too if only a step after it failed
    given: list[str] | None = None  # of each text that the model was given, its hash in `given.jsonl`
    inputs: str = ""  # as in `StageRun`: the same for the same question to the same model
    reused: bool = False  # taken over from an earlier row
    warnings: list[str] = []
    error: str | None = None


class Row(_Model):
    """A setting, as it was asked for."""

    name: str
    pipeline: str
    steps: list[str]
    args: dict[str, dict[str, Any]]  # by step, the manifest's included
    env: list[str]  # the names of the environment variables
    copied: bool = False  # from a saved result, so nothing is asked


class Asked(_Model):
    query: str
    expect: tuple[str, ...]
    reference: str | None = None


class Fingerprint(_Model):
    """Hashes of all that the answers depend on, as far as Lyra can see it."""

    parts: dict[str, str]  # by a name for people
    rows: dict[str, dict[str, str]]  # by row, and in it by a name for people
    files: dict[str, str] | None  # that differ from the commit; None if git can't tell

    def differs(self, other: Fingerprint) -> list[str]:
        """The parts that aren't the same in both, in words."""
        found = [name for name in self.parts if self.parts[name] != other.parts.get(name)]
        found += [
            f"the variant `{name}`"
            for name in {**self.rows, **other.rows}
            if (name in self.rows) != (name in other.rows)
        ]
        both = [name for name in self.rows if name in other.rows]
        changed: dict[str, list[str]] = {}
        for row in both:
            mine, others = self.rows[row], other.rows[row]
            for name in {**mine, **others}:
                if mine.get(name) != others.get(name):
                    changed.setdefault(name, []).append(f"`{row}`")
        found += [name if len(rows) == len(both) else f"{name} of {', '.join(rows)}" for name, rows in changed.items()]
        if self.files is not None and other.files is not None:
            files = _other_files(self.files, other.files)
            found += [f"what isn't committed in {files}"] if files else []
        elif self.files != other.files:
            found.append("whether git knows the code")
        return found


def _other_files(mine: dict[str, str], others: dict[str, str]) -> str:
    """The first of those that aren't the same in both, and how many more there are."""
    names = [name for name in {**mine, **others} if mine.get(name) != others.get(name)]
    return ", ".join(names[:NAMED]) + (f" and {len(names) - NAMED} more" if len(names) > NAMED else "")


class About(_Model):
    """What a run asks: its `run.json`."""

    schema_: Annotated[Literal[1], Field(alias="schema")] = 1
    id: Annotated[str, Field(pattern=RUN_ID)]
    at: datetime  # when it began
    lyra: str  # the version
    commit: str | None  # of the target
    pipeline: str
    fingerprint: Fingerprint
    rows: list[Row]
    questions: list[Asked]
    runs: int  # how often each question is asked in each row
    seed: int  # for what is left to chance later
    before: Saved | None = None  # the saved result that is the first row
    skipped: int = 0  # questions that couldn't be asked
    notes: list[str] = []  # what there was to say before the first question

    @property
    def against(self) -> str | None:
        return self.before.name if self.before else None


class Run:
    """A run as it is on the disk. One process at a time writes to it, while it holds `asking`."""

    kept = True

    def __init__(
        self, folder: Path, about: About, lines: dict[tuple[str, str, int], Line], texts: dict[str, str]
    ) -> None:
        self.folder, self.about = folder, about
        self.lines = lines  # by row, question and number
        self.questions = [Question(one.query, one.expect, one.reference) for one in about.questions]
        self._texts = texts

    @property
    def id(self) -> str:
        return self.about.id

    def given(self, line: Line) -> list[str] | None:
        """The texts that the model was given for this answer. None if nothing says so."""
        return None if line.given is None else [self._texts[one] for one in line.given]

    def to_ask(self, row: str) -> list[tuple[str, int]]:
        """The questions of a row that have no result, by key and number, in their order."""
        every = [(question.key, number) for question in self.questions for number in range(1, self.about.runs + 1)]
        return [one for one in every if (line := self.lines.get((row, *one))) is None or line.result is None]

    @property
    def complete(self) -> bool:
        """Whether every row has been asked to its end. A row whose first question fails ends there."""
        return all(self.ended(row.name) for row in self.about.rows if not row.copied)

    @property
    def there(self) -> tuple[int, int]:
        """How many answers there are, and how many there will be, without those of a saved result."""
        asked = [row.name for row in self.about.rows if not row.copied]
        of = len(asked) * len(self.questions) * self.about.runs
        return of - sum(len(self.to_ask(row)) for row in asked), of

    def answers(self, row: str, question: str) -> list[Line]:
        """What a row has for a question: an answer or an error for each time it was asked."""
        numbers = range(1, self.about.runs + 1)
        return [line for number in numbers if (line := self.lines.get((row, question, number)))]

    def ended(self, row: str) -> bool:
        left = self.to_ask(row)
        nothing_worked = len(left) == len(self.questions) * self.about.runs
        failed = [one for one in left if (row, *one) in self.lines]
        return bool(failed) if nothing_worked and left else len(failed) == len(left)

    def answered(self, number: int) -> dict[str, StageOutput]:
        """The answers there are, for `Trial.run`. Only those of this number, or all of a question's would be one. None of
        a saved result, since they are of older code."""
        asked = {row.name for row in self.about.rows if not row.copied}
        return {
            line.inputs: StageOutput(answer=line.answer, given=self.given(line), seconds=0, cold=False)
            for line in self.lines.values()
            if line.row in asked and line.number == number and line.inputs and line.answer is not None
        }

    def write(self, line: Line, given: Sequence[str] | None) -> None:
        """Keep an answer. It is on the disk when this returns."""
        hashes = None if given is None else [_hash(text) for text in given]
        new = {one: text for one, text in zip(hashes or [], given or [], strict=True) if one not in self._texts}
        line = line.model_copy(update={"given": hashes})
        try:  # the texts first, so that no line is without them
            append_lines(self.folder / "given.jsonl", [{"id": one, "text": text} for one, text in new.items()])
            append_lines(self.folder / "results.jsonl", [line.model_dump(mode="json")])
        except OSError as error:
            raise LyraError(f"the answer can't be kept in {self.folder}: {error}") from error
        self._texts |= new
        self.lines[line.row, line.question, line.number] = line


class Unkept(Run):
    """A run of pipelines of which nothing is kept. Nothing of it is on the disk."""

    kept = False

    def __init__(self, about: About) -> None:
        super().__init__(Path(), about, {}, {})

    def write(self, line: Line, given: Sequence[str] | None) -> None:
        self.lines[line.row, line.question, line.number] = line


# --- a comparison and its run ---------------------------------------------------------------------------------


def plan_run(
    home: Path,
    manifest: Manifest,
    hooks: bytes,
    pipeline: str,
    plans: Mapping[str, Plan],
    questions: Sequence[Question],
    runs: int,
    before: Saved | None,
    kept: bool = True,
) -> About:
    """What is to be asked, by the row's name, and what the answers will depend on, which matters only if they are kept.
    `hooks` is the file's content."""
    commit = target_commit(manifest.root)
    parts = {
        "the pipeline": pipeline,
        "`root`": str(manifest.root),
        "`python`": str(manifest.python),
        "the hooks file": hashlib.sha256(hooks).hexdigest(),
        "the target's commit": commit,
        "the questions": [question.key for question in questions],
        "how often each question is asked": runs,
        "the saved result": before and before.model_dump(mode="json"),
        "Lyra's version": version("lyra-mcp"),
    }
    at = datetime.now(UTC).replace(microsecond=0)
    rows = [
        Row(
            name=name,
            pipeline=plan.pipeline,
            steps=[one.name for one in plan.steps],
            args=plan.args,
            env=sorted(plan.env),
        )
        for name, plan in plans.items()
    ]
    if before:
        old = Row(
            name=BEFORE, pipeline=before.pipeline, steps=before.steps, args=before.args, env=before.env, copied=True
        )
        rows.insert(0, old)
    return About(
        id=_next_id(at, kept_runs(home, manifest.name)),
        at=at,
        lyra=version("lyra-mcp"),
        commit=commit,
        pipeline=pipeline,
        fingerprint=Fingerprint(
            parts={name: _hash(value) for name, value in parts.items()},
            rows={name: _setting(plan) for name, plan in plans.items()},
            files=uncommitted(manifest.root, home) if manifest.root else None,
        )
        if kept
        else Fingerprint(parts={}, rows={}, files=None),
        rows=rows,
        questions=[Asked(query=one.query, expect=one.expect, reference=one.reference) for one in questions],
        runs=runs,
        seed=random.SystemRandom().getrandbits(32),
        before=before,
    )


def _next_id(at: datetime, there: list[str]) -> str:
    """After all that are there, since the last one is the newest: also within a second, or after the clock was set."""
    if there and (last := datetime.strptime(there[0][:15], ID_TIME).replace(tzinfo=UTC)) >= at:
        at = last + timedelta(seconds=1)
    return f"{at:{ID_TIME}}-{''.join(secrets.choice(string.ascii_lowercase) for _ in range(4))}"


def _setting(plan: Plan) -> dict[str, str]:
    found = {"the steps": _hash([stage.name for stage in plan.steps]), "the environment": _hash(plan.env)}
    for stage in plan.steps:
        config = stage.model_dump(include={"kind", "call", "url", "headers", "input", "output"})
        for name, value in {**config, "args": plan.args[stage.name]}.items():
            found[f"`{stage.name}.{name}`"] = _hash(value)
    return found


@contextmanager
def asking(home: Path, project: str) -> Iterator[None]:
    """Hold the project's questions. InputError if another process does: its answers and ours would mix."""
    try:
        with held(_private(home, project) / "asking.lock", WAIT_S):
            yield
    except HeldError:
        raise InputError(
            f"another process is asking {project}'s questions, and keeps the answers. Wait until it is done, or end it"
        ) from None


def open_run(
    home: Path,
    project: str,
    about: About,
    before: Saved | None = None,
    fresh: bool = False,
    judged: Callable[[Run], bool] = lambda run: True,
) -> tuple[Run, list[str]]:
    """The run that already has answers to all this, or a new one; and what the user should know about it.

    Needs `asking`. The newest run that depends on the same goes on, or is shown again if nothing is left to ask.
    `judged` says of a complete one whether all its answers have their labels.
    """
    others = [(one, found) for one in _by_use(home, project) if (found := _readable(home, project, one))]
    same = next((one for one, found in others if found.fingerprint == about.fingerprint), None)
    if same is None or fresh:
        run = _new(home, project, about)
        notes = [] if fresh else _left_behind(home, project, others, about, judged)
    else:
        run = read_run(home, project, same)
        for name in ("given.jsonl", "results.jsonl"):
            cut_torn_line(run.folder / name)
        notes = _going_on(run)
    try:
        replace_file(run.folder.parent / LAST, run.id.encode())
    except OSError as error:
        raise LyraError(f"the answers can't be kept in {run.folder.parent}: {error}") from error
    if before and before.answers:
        notes += _copy_before(home, project, before, run)
    return run, notes


def changed_meanwhile(about: About, root: Path | None, home: Path) -> list[str]:
    """A note if files of the target's repo aren't as they were before the first question. The next comparison takes
    that for a change of the code."""
    then, now = about.fingerprint.files, uncommitted(root, home) if root else None
    files = "" if then is None or now is None else _other_files(now, then)
    return [
        f"careful: {files} changed in the RAG's repo while it was asked. If the RAG writes that itself, have git ignore "
        "it, or the same comparison will ask everything again"
    ] * bool(files)


def _going_on(run: Run) -> list[str]:
    done, of = run.there
    if not done:
        return []
    blind = run.about.fingerprint.files is None
    careful = "careful: " if blind else ""
    unseen = ". Lyra can't see whether the code has changed since, for lack of git" if blind else ""
    if done == of:
        return [f"{careful}nothing was asked: this is the run of {when(run.about.at)}{unseen}. --fresh starts anew"]
    return [f"{careful}went on with the run of {when(run.about.at)}: {done} of {of} answers were there{unseen}"]


def _left_behind(
    home: Path, project: str, others: list[tuple[str, About]], about: About, judged: Callable[[Run], bool]
) -> list[str]:
    """That the last run isn't gone on with, if there was something left to do in it, and why."""
    if not others:
        return []
    newest, found = others[0]
    try:
        run = read_run(home, project, newest)
        if not run.there[0] or (run.complete and judged(run)):
            return []
    except InputError:
        return []
    lacks = "judged to its end" if run.complete else "complete"
    differs = ", ".join(about.fingerprint.differs(found.fingerprint))
    return [f"the run of {when(found.at)} wasn't {lacks}, and this is a new one, since this has changed: {differs}"]


def _copy_before(home: Path, project: str, before: Saved, run: Run) -> list[str]:
    assert before.answers
    try:
        source = read_run(home, project, before.answers.run)
    except InputError as error:
        return [f"the answers behind `{before.name}` can't be used, only the numbers it holds itself: {error}"]
    keys = {question.key for question in run.questions}
    for (row, key, number), line in source.lines.items():
        if row == before.answers.row and key in keys and line.result and (BEFORE, key, number) not in run.lines:
            run.write(line.model_copy(update={"row": BEFORE}), source.given(line))
    return []


def when(at: datetime) -> str:
    """The user's time of the day, with the date if it isn't today."""
    here, now = at.astimezone(), datetime.now().astimezone()
    return f"{here:%H:%M}" if here.date() == now.date() else f"{here:%Y-%m-%d %H:%M}"


def clear_up(home: Path, project: str, run: Run, spared: Collection[str] = ()) -> list[str]:
    """Delete the project's other runs, now that this one is complete, but for those behind a saved result and the
    `spared`. Needs `asking`. The notes say what had to stay. `judging.close_run` rescues the user's labels first."""
    kept = {run.id, *spared}
    for name in saved_names(home, project):
        try:
            saved = load(home, project, name)
        except LyraError as error:  # it may point to any of them
            return [f"no older answers were deleted, since they may belong to a saved result: {error}"]
        if saved.answers:
            kept.add(saved.answers.run)
    folder = _folder(home, project)
    for old in [path for path in folder.iterdir() if re.fullmatch(RUN_ID, path.name) and path.name not in kept]:
        try:
            patiently(partial((old / "run.json").unlink, missing_ok=True), 0.3)  # without it, it is no run
            shutil.rmtree(old)
        except OSError:  # a page of it is open, say; the next time will do
            continue
    return []


# --- the files ------------------------------------------------------------------------------------------------


def kept_runs(home: Path, project: str) -> list[str]:
    """Their ids, the newest first."""
    paths = [path.parent.name for path in _folder(home, project).glob("*/run.json")]
    return sorted((name for name in paths if re.fullmatch(RUN_ID, name)), reverse=True)


def _by_use(home: Path, project: str) -> list[str]:
    """The ids of the kept runs: the one that was opened last, which may be an older one, and then the newest first."""
    runs = kept_runs(home, project)
    try:
        last = patiently((_folder(home, project) / LAST).read_bytes, 0.3).decode("utf-8", "replace")
    except OSError:
        last = ""
    return sorted(runs, key=lambda one: one != last)  # which leaves the others in their order


def newest_complete(home: Path, project: str) -> tuple[Run | None, Run | None]:
    """The complete run that was opened last, or else the newest; and one that was opened or begun later and isn't
    complete."""
    later = None
    for id in _by_use(home, project):
        run = read_run(home, project, id)
        if run.complete:
            break
        later = later or run
    else:
        return None, later
    if later is None:
        begun = (read_run(home, project, id) for id in kept_runs(home, project) if id > run.id)
        later = next((one for one in begun if not one.complete), None)
    return run, later


def read_run(home: Path, project: str, id: str) -> Run:
    """A run as it is now. InputError if there is none, or if something in it makes no sense."""
    about = _about(home, project, id)
    folder = _folder(home, project) / id
    # The answers first: while they are being written, the text of each is there before it.
    answers, texts = list(read_lines(folder / "results.jsonl")), {}
    for number, data in read_lines(folder / "given.jsonl"):
        if not (isinstance(data.get("id"), str) and isinstance(data.get("text"), str)):
            raise broken(folder / "given.jsonl", number, "it has no `id` and `text`")
        texts[data["id"]] = data["text"]
    lines: dict[tuple[str, str, int], Line] = {}
    for number, data in answers:
        try:
            line = Line.model_validate(data)
        except ValidationError as error:
            raise broken(folder / "results.jsonl", number, first_mistake(error)) from error
        if any(one not in texts for one in line.given or []):
            raise broken(folder / "results.jsonl", number, "`given.jsonl` lacks what the model was given")
        lines[line.row, line.question, line.number] = line
    return Run(folder, about, lines, texts)


def _about(home: Path, project: str, id: str) -> About:
    if not re.fullmatch(RUN_ID, id):
        raise InputError(f"{id!r} is no run of Lyra's")
    path = _folder(home, project) / id / "run.json"
    try:
        data = json.loads(patiently(path.read_bytes, 0.3))
    except FileNotFoundError:
        raise InputError(f"the run {id} is gone") from None
    except (OSError, ValueError, RecursionError) as error:
        raise InputError(f"{path} can't be read: {error}. --fresh starts anew") from error
    schema = data.get("schema") if isinstance(data, dict) else None
    if isinstance(schema, int) and schema > SCHEMA:
        raise InputError(f"{path} was written by a newer version of Lyra, {data.get('lyra')}")
    try:
        return About.model_validate(data)
    except ValidationError as error:
        raise InputError(f"{path} can't be read: {first_mistake(error)}. --fresh starts anew") from error


def _readable(home: Path, project: str, id: str) -> About | None:
    """None for a run of a newer Lyra, or a broken one: it can't be the one that is looked for."""
    try:
        return _about(home, project, id)
    except InputError:
        return None


def _new(home: Path, project: str, about: About) -> Run:
    folder = _private(home, project, about.id)
    try:
        replace_file(folder / "run.json", _json(about.model_dump(mode="json", by_alias=True)))
    except OSError as error:
        raise LyraError(f"the answers can't be kept in {folder}: {error}") from error
    return Run(folder, about, {}, {})


def _folder(home: Path, project: str) -> Path:
    return home / "answers" / project


def _private(home: Path, *names: str) -> Path:
    """A folder under `answers` that only the user can open."""
    folder = home / "answers"
    try:
        home.mkdir(parents=True, exist_ok=True)
        for name in ("", *names):
            folder = folder / name
            folder.mkdir(mode=0o700, exist_ok=True)
    except OSError as error:
        raise LyraError(f"{folder} can't be made, where the answers are kept: {error}") from error
    return folder


def read_lines(path: Path) -> Iterator[tuple[int, dict[str, Any]]]:
    """Each line with its number. What a stop left behind the last line break is no line."""
    try:
        data = patiently(path.read_bytes, 0.3)
    except FileNotFoundError:
        return
    except OSError as error:
        raise InputError(f"{path} can't be read: {error}. --fresh starts anew") from error
    for number, line in enumerate(data.split(b"\n")[:-1], 1):
        try:
            found = json.loads(line)
        except (ValueError, RecursionError) as error:
            raise broken(path, number, str(error)) from error
        if not isinstance(found, dict):
            raise broken(path, number, "it is no table")
        yield number, found


def cut_torn_line(path: Path) -> None:
    """Without the piece of a line at the end, the next one would be a part of it."""
    try:
        data = path.read_bytes()
        whole = data.rfind(b"\n") + 1
        if whole < len(data):
            os.truncate(path, whole)
    except FileNotFoundError:
        pass
    except OSError as error:
        raise LyraError(f"{path} can't be written: {error}") from error


def append_lines(path: Path, lines: list[dict[str, Any]]) -> None:
    if lines:
        with path.open("ab") as file:
            file.write(b"".join(_json(line) + b"\n" for line in lines))
            file.flush()
            os.fsync(file.fileno())


def _json(data: Any) -> bytes:
    return json.dumps(data, ensure_ascii=False).encode("utf-8", "replace")


def broken(path: Path, line: int, why: str) -> InputError:
    return InputError(f"{path}, line {line}, can't be read: {why}. --fresh starts anew")


def first_mistake(error: ValidationError) -> str:
    first = error.errors()[0]
    return f"{'.'.join(map(str, first['loc']))}: {first['msg']}"


def _hash(value: Any) -> str:
    """Of a text, or of data whose keys may be in any order."""
    data = value if isinstance(value, str) else json.dumps(value, sort_keys=True)
    return hashlib.sha256(data.encode("utf-8", "replace")).hexdigest()[:32]
