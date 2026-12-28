"""A project's own questions, each with words from the passage that answers it: `<home>/questions/<project>.toml`."""

from __future__ import annotations

import hashlib
import json
import re
import threading
import tomllib
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

from lyra.errors import LyraError
from lyra.lock import patiently, replace_file

SCHEMA = 1
MIN_QUOTE = 8  # letters and digits; anything shorter is in too many passages
KEPT_CONTROLS = "\t\n\r"
DASHES = str.maketrans(dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2015", "-"))
SIGNS, CLOSING = ".,;:!?", r"'\")\u2019\u201d"
QUOTES = r"['\"()\u2018-\u201f\u3001\u3002]"
# What only joins, ends or encloses words. A sign that is part of a word means something: 1.5, -5, A-, .NET, !=, 5'11.
PUNCTUATION = re.compile(
    rf"(?<=[^\s{SIGNS}])[{SIGNS}]+(?=[\s{CLOSING}]|$)|\s[!?]+$"  # after a word, or at the end
    r"|(?<=\w)[,;-]+(?=[^\W\d])"  # between two words
    r"|(?<=\s)-+(?=\s)"
    rf"|(?<!\d){QUOTES}|{QUOTES}(?!\d)"
)

_adding = threading.Lock()


class QuestionError(LyraError):
    """A question set, or a question that was to be added, is wrong. `problems` holds every mistake found."""

    def __init__(self, problems: Sequence[str]) -> None:
        self.problems = list(problems)
        super().__init__("\n".join(self.problems))


def _essence(text: str) -> str:
    """What two texts are compared by: their letters and digits.

    So broken lines, hyphens, Markdown and kinds of quotation marks don't matter, as text from a PDF needs.
    """
    folded = unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", text).casefold())
    return "".join(filter(str.isalnum, folded))


@dataclass(frozen=True)
class Question:
    query: str
    expect: tuple[str, ...]  # quotes, of which one is enough; empty: nothing in the data answers it
    reference: str | None = None

    @property
    def key(self) -> str:
        """Stands for the question in saved results, which hold no text of it."""
        return hashlib.sha256(json.dumps([self.query, self.expect, self.reference]).encode("utf-8")).hexdigest()[:12]

    @property
    def answerable(self) -> bool:
        return bool(self.expect)

    def right(self, content: str) -> bool:
        """Whether a document holds one of the quotes."""
        found = _essence(content)
        return any(quote in found for quote in self._quotes)

    @cached_property
    def _quotes(self) -> list[str]:
        return [_essence(quote) for quote in self.expect]


def questions_path(home: Path, project: str) -> Path:
    return home / "questions" / f"{project}.toml"


def read_questions(path: Path) -> list[Question]:
    """The project's questions; none without a file. QuestionError names every mistake in it."""
    data = _read(path)
    return [] if data is None else _parse(path, data)


def add_questions(path: Path, new: list[Question]) -> int:
    """Add them all, or none if one is wrong, and return how many there are then. What was in the file stays as it is.

    Threads take turns. Of two processes that add at the same moment, the last one wins.
    """
    with _adding:
        data = _read(path)
        old = [] if data is None else _parse(path, data)
        problems = _problems([_table(question) for question in new], old)
        if problems:
            raise QuestionError(problems)
        if not new:
            return len(old)
        data = data or f"schema = {SCHEMA}\n".encode()
        newline = "\r\n" if b"\r\n" in data else "\n"
        added = "".join(f"\n[[questions]]\n{_toml(question)}" for question in new)
        whole = data + added.replace("\n", newline).encode("utf-8")
        try:
            complete = _parse(path, whole) == old + new
        except QuestionError:
            complete = False
        if not complete:  # the old ones may be written as `questions = [{...}]`
            message = f"{path.name}: nothing was added, since the file doesn't take a [[questions]] table at its end"
            raise QuestionError([message])
        try:
            replace_file(path, whole)
        except OSError as error:
            raise LyraError(f"{path} can't be written: {error}") from error
        return len(old) + len(new)


def _read(path: Path) -> bytes | None:
    try:
        return patiently(path.read_bytes, 0.3)
    except FileNotFoundError:
        return None
    except OSError as error:
        raise QuestionError([f"{path.name}: can't be read: {error}"]) from error


def _parse(path: Path, data: bytes) -> list[Question]:
    try:
        file = tomllib.loads(data.decode("utf-8-sig"))
    except (ValueError, RecursionError) as error:  # not UTF-8, not TOML, or nested too deep
        raise QuestionError([f"{path.name}: isn't valid TOML: {error}"]) from error
    problems = [f"`{key}`: unknown key" for key in file if key not in ("schema", "questions")]
    if "schema" not in file:
        problems.append(f"`schema` is missing. Write `schema = {SCHEMA}` at the top")
    elif file["schema"] != SCHEMA or isinstance(file["schema"], bool):
        problems.append(f"`schema` must be {SCHEMA}")
    tables = file.get("questions", [])
    if isinstance(tables, list):
        problems += _problems(tables)
    else:
        problems.append("each question needs a table of its own, under [[questions]] with two brackets")
    if problems:
        raise QuestionError([f"{path.name}: {problem}" for problem in problems])
    return [Question(table["query"], tuple(table["expect"]), table.get("reference")) for table in tables]


def _table(question: Question) -> dict[str, Any]:
    """The question as the file has it."""
    table = {"query": question.query, "expect": list(question.expect), "reference": question.reference}
    return {name: value for name, value in table.items() if value is not None}


def _toml(question: Question) -> str:
    # JSON's way to write text and lists of text is one of TOML's, but for controls that `_problems` refuses.
    return "".join(f"{name} = {json.dumps(value, ensure_ascii=False)}\n" for name, value in _table(question).items())


def _problems(tables: list[Any], old: list[Question] | None = None) -> list[str]:
    """What is wrong with these questions. With `old`, they are to be added to those."""
    word = "question" if old is None else "new question"
    asked = {_topic(question.query): f"question {number}" for number, question in enumerate(old or [], 1)}
    problems = []
    for number, table in enumerate(tables, 1):
        query = table.get("query") if isinstance(table, dict) else None
        found = _mistakes(table) + (_unprintable(table) if old is not None else [])
        if isinstance(query, str) and query.strip():
            first = asked.setdefault(_topic(query), f"{word} {number}")
            if first != f"{word} {number}":
                found.append(f"{first} asks the same")
        problems += [f"{word} {number}{_start(query)}: {mistake}" for mistake in found]
    return problems


def _topic(query: str) -> str:
    """What two questions are compared by: their words. Unlike a quote's, their signs count: C++ isn't C#."""
    folded = unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", query).casefold())
    return " ".join(PUNCTUATION.sub(" ", folded.translate(DASHES)).split()) or query.strip()


def _start(query: Any) -> str:
    """The first words, in brackets, to find the question by."""
    text = " ".join(query.split()) if isinstance(query, str) else ""
    text = "".join(c if c.isprintable() else "\ufffd" for c in text)
    return f" ({text[:40].rstrip()}\u2026)" if len(text) > 40 else f" ({text})" if text else ""


def _mistakes(table: Any) -> list[str]:
    if not isinstance(table, dict):
        return ["must be a table"]
    found = [f"`{key}`: unknown key" for key in table if key not in ("query", "expect", "reference")]
    query, expect = table.get("query"), table.get("expect")
    if "query" not in table:
        found.append("`query` is missing")
    elif not isinstance(query, str):
        found.append("`query` must be text")
    elif not query.strip():
        found.append("`query` is blank")
    if "expect" not in table:
        found.append("`expect` is missing. Write `expect = []` if nothing in the data answers it")
    elif not isinstance(expect, list) or not all(isinstance(quote, str) for quote in expect):
        found.append("`expect` must be a list of texts")
    else:
        found += [
            f"the quote {quote[:40]!r} has fewer than {MIN_QUOTE} letters and digits, so it could be in any passage"
            for quote in expect
            if len(_essence(quote)) < MIN_QUOTE
        ]
    if not isinstance(table.get("reference", ""), str):
        found.append("`reference` must be text")
    return found


def _unprintable(table: dict[str, Any]) -> list[str]:
    """Characters that a file or a terminal can't take, in each of the texts."""
    found = []
    for name, value in table.items():
        for char in dict.fromkeys("".join(value)):
            if unicodedata.category(char) == "Cs":
                found.append(f"`{name}` holds half a surrogate pair, U+{ord(char):04X}")
            elif unicodedata.category(char) == "Cc" and char not in KEPT_CONTROLS:
                found.append(f"`{name}` holds the control character U+{ord(char):04X}")
    return found
