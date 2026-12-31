"""What is kept of a comparison, to compare the RAG with later: `<home>/results/<project>/<name>.json`.

A file holds no text of a question or a document, no document's id, and no value of an environment variable.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from lyra.errors import InputError, LyraError, NotFoundError
from lyra.lock import patiently, replace_file
from lyra.manifest import NAME

if TYPE_CHECKING:
    from lyra.measure import Comparison
    from lyra.questions import Question

SCHEMA = 1
# How the runs in `lyra.answers` are called: when one began, in UTC, and four letters. No other name becomes a path.
RUN_ID = r"^[0-9]{8}-[0-9]{6}-[a-z]{4}$"


@dataclass(frozen=True)
class Result:
    """What one question gave under one row."""

    ranks: dict[str, int | None]  # by document step: the place of the first right document, from 1
    documents: int | None  # how many the last document step returned; None without such a step
    characters: int | None  # in them
    scores: dict[str, float | None]
    seconds: float | None  # None if a stage had to load something first


class Kept(BaseModel):
    """Where the answers behind a saved result are: a run in `lyra.answers`, and a row of it."""

    model_config = ConfigDict(frozen=True)

    run: Annotated[str, Field(pattern=RUN_ID)]
    row: str
    runs: int  # how often each question was asked


class HadFacts(BaseModel):
    """Whether a question's answer had its facts, and which those were, as a hash."""

    model_config = ConfigDict(frozen=True)

    had: bool
    of: str


def facts_hash(question: Question) -> str:
    """With the question's text, or a short fact could be guessed from it."""
    return hashlib.sha256(json.dumps([question.query, question.facts]).encode("utf-8")).hexdigest()[:12]


class Saved(BaseModel):
    """The baseline of an earlier comparison."""

    model_config = ConfigDict(frozen=True)

    name: str
    at: datetime  # when its run began
    lyra: str  # the version
    commit: str | None  # of the target
    pipeline: str
    steps: list[str]
    args: dict[str, dict[str, Any]]  # by step
    env: list[str]  # the names of the variables that the manifest set
    results: dict[str, Result]  # by the question's key
    answers: Kept | None = None  # None if none were kept, as before Lyra 0.4
    facts: dict[str, HadFacts] = {}  # by the key of each question that has some


def saved_names(home: Path, project: str) -> list[str]:
    return sorted(path.stem for path in _folder(home, project).glob("*.json") if NAME.match(path.stem))


def may_save(home: Path, project: str, name: str, replace: bool = False, against: str | None = None) -> None:
    """InputError if a run that is compared with `against` can't be saved under the name. For before the run."""
    path = _path(home, project, name)
    if name == against:
        raise InputError(f"{name!r} is what this run is compared with. Save it under another name")
    if path.exists() and not replace:
        replaces = f"`lyra compare {project} --save {name} --replace` replaces it"
        raise InputError(f"there is a saved result {name!r} already. Another name keeps both, and {replaces}")


def refuse_partial(before: Saved, name: str, questions: Sequence[Question]) -> None:
    """InputError if `before` lacks some of the questions, all of which the pipeline can be asked. A run compared with
    it leaves them out, and so would a result saved from that run as `name`, and each one after it."""
    both = sum(question.key in before.results for question in questions)
    if both < len(questions):
        raise InputError(
            f"{before.name!r} has {both} of the {len(questions)} questions that there are now. A comparison with it asks "
            f"no others, so `{name}` would lack them too. Save `{name}` in a run of its own, without a comparison"
        )


def save(home: Path, project: str, name: str, comparison: Comparison, replace: bool = False) -> None:
    """Keep the project as it was in this comparison: its baseline, without the variants."""
    may_save(home, project, name, replace, comparison.against)
    if not comparison.rows:
        raise InputError(f"nothing was saved as {name!r}, since not all questions have been asked yet")
    row = comparison.baseline
    if row.failed:
        what = f"{row.failed} question{'s' * (row.failed != 1)} failed"
        raise InputError(f"nothing was saved as {name!r}, since {what}. The first error: {row.error}")
    data = {
        "schema": SCHEMA,
        "at": comparison.at.isoformat(),
        "lyra": version("lyra-mcp"),
        "commit": comparison.commit,
        "pipeline": row.pipeline,
        "steps": row.steps,
        "args": row.args,
        "env": row.env,
        "results": {key: asdict(result) for key, result in row.results.items()},
        "answers": comparison.run and {"run": comparison.run.id, "row": row.name, "runs": comparison.run.runs},
        "facts": {key: one.model_dump() for key, one in row.answers.had_facts.items()} if row.answers else {},
    }
    path = _path(home, project, name)
    try:
        replace_file(path, json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8"))
    except OSError as error:
        raise LyraError(f"the result {path} can't be written: {error}") from error


def load(home: Path, project: str, name: str) -> Saved:
    """A saved result. The error for one that isn't there or makes no sense lists those there are."""
    path, known = _path(home, project, name), saved_names(home, project)
    try:
        data = json.loads(patiently(path.read_bytes, 0.3))
        schema = data.get("schema") if isinstance(data, dict) else None
        if isinstance(schema, int) and schema > SCHEMA:
            why = f"was written by a newer version of Lyra, {data.get('lyra')}"
        elif schema != SCHEMA:
            why = "can't be read: it has no `schema` that Lyra knows"
        else:
            return Saved.model_validate({**data, "name": name})
    except FileNotFoundError:
        raise NotFoundError("saved result", name, known) from None
    except ValidationError as error:
        first = error.errors()[0]
        why = f"can't be read: {'.'.join(map(str, first['loc']))}: {first['msg']}"
    except (OSError, ValueError, RecursionError) as error:
        why = f"can't be read: {error}"
    raise InputError(f"the saved result {name!r} {why}. Known: {', '.join(known)}")


def _folder(home: Path, project: str) -> Path:
    return home / "results" / project


def _path(home: Path, project: str, name: str) -> Path:
    if not NAME.match(name):
        raise InputError(f"a saved result can't be called {name!r}: names use lower-case letters, digits, `-` and `_`")
    return _folder(home, project) / f"{name}.json"
