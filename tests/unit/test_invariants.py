"""Rules that the code assumes, attacked with generated input. Each was broken at least once while v3 was built."""

from __future__ import annotations

import os
import random
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from lyra.cli import _outcome
from lyra.engine import Engine
from lyra.errors import InputError
from lyra.lock import replace_file
from lyra.manifest import Variant
from lyra.measure import measure
from lyra.questions import Question, QuestionError, add_questions
from lyra.results import load, save
from tests.toy import make_home
from tests.unit.test_engine import OTHER_ENV, QUESTION, Fakes, check, edit

WORDS = [
    "cats",
    "Do",
    "x",
    "é",
    "C++",
    "C#",
    "A-",
    ".NET",
    "!=",
    "1.5",
    "-5",
    "2-3",
    "??",
    "..",
    "node.js",
    "ang",
    "猫",
]


@pytest.fixture
def home(tmp_path: Path) -> Path:
    return make_home(tmp_path)


def same(folder: Path, one: str, other: str) -> bool:
    path = folder / "toy.toml"
    path.unlink(missing_ok=True)
    add_questions(path, [Question(one, ())])
    try:
        add_questions(path, [Question(other, ())])
    except QuestionError:
        return True
    return False


@pytest.mark.parametrize("seed", range(150))
def test_only_capitals_spaces_and_the_end_make_no_new_question(tmp_path: Path, seed: int) -> None:
    chance = random.Random(seed)
    words = [chance.choice(WORDS) for _ in range(chance.randint(1, 5))]
    words.append(chance.choice(["cats", "C++", "A-", "1.5", "stra\u00dfe", "猫"]))  # no sign that stands alone
    told = [chance.choice([word, word.upper(), word.lower()]) for word in words]
    space = chance.choice([" ", "  ", "\n", "\u00a0"])
    end = chance.choice(["", "?", ".", "!", "?!", "...", "\u2026"])
    assert same(tmp_path, " ".join(words) + "?", f" {space.join(told)}{end}{space}"), (words, told, end)
    place = chance.randrange(len(words))
    word = words[place]
    near = [f"{word}-", f"-{word}", f".{word}", f"{word}+", f"{word},", f"({word})", f'"{word}"', f"{word}?"]
    other = chance.choice(near + [one for one in WORDS if one.casefold() != word.casefold()])
    changed = [*words[:place], other, *words[place + 1 :], "end"]
    assert not same(tmp_path, " ".join([*words, "end"]), " ".join(changed)), (words, changed)


@pytest.mark.parametrize("old", [b"old", None])
@pytest.mark.parametrize("step", ["write", "copymode", "replace", None])
def test_a_file_is_the_old_one_or_the_new_one_and_nothing_else_is_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, old: bytes | None, step: str | None
) -> None:
    """`step` is where the disk or another program gets in the way."""
    path = tmp_path / "toy.json"
    if old is not None:
        path.write_bytes(old)

    def fails(*args: Any, **more: Any) -> None:
        raise OSError(28, "No space left on device")

    make = tempfile.NamedTemporaryFile

    def unwritable(*args: Any, **more: Any) -> Any:
        file = make(*args, **more)
        monkeypatch.setattr(file, "write", fails)
        return file

    if step == "write":
        monkeypatch.setattr(tempfile, "NamedTemporaryFile", unwritable)
    elif step == "copymode":
        monkeypatch.setattr(shutil, "copymode", fails)
    elif step == "replace":
        monkeypatch.setattr(os, "replace", fails)
    if step is None:
        replace_file(path, b"new")
    else:
        with pytest.raises(OSError, match="No space left"):
            replace_file(path, b"new")
    kept = b"new" if step is None else old
    assert {file.name: file.read_bytes() for file in tmp_path.iterdir()} == ({} if kept is None else {path.name: kept})


@pytest.mark.parametrize("seed", range(60))
def test_a_trial_has_the_hooks_as_they_were_whatever_happens_to_the_file(home: Path, seed: int) -> None:
    chance = random.Random(seed)
    hooks = home / "projects" / "own" / "toy_hooks.py"
    hooks.parent.mkdir()
    (home / "projects" / "toy_hooks.py").rename(hooks)
    edit(home / "projects" / "toy.toml", '"toy_hooks.py"', '"own/toy_hooks.py"')
    before = hooks.read_bytes()

    def write(text: bytes) -> None:
        hooks.parent.mkdir(exist_ok=True)
        hooks.write_bytes(text)

    events: list[Callable[[], None]] = [
        lambda: write(before + b"\n# edited\n"),
        lambda: write(before),
        lambda: hooks.unlink(missing_ok=True),
        lambda: shutil.rmtree(hooks.parent, ignore_errors=True),
        lambda: None,
    ]
    fakes = Fakes()
    engine = Engine(home, fakes)
    seen = 0
    copies: set[Path] = set()
    with engine.trial("toy") as trial:
        for _ in range(6):
            chance.choice(events)()
            done = trial.run(trial.plan("query", chance.choice([Variant(), OTHER_ENV])), QUESTION)
            assert done.status == "ok", done.error
            for fake in fakes.made[seen:]:  # those that were started for this run
                used = fake.manifest.hooks
                assert used and used.read_bytes() == before
                copies |= {used} - {hooks}
            seen = len(fakes.made)
    assert not [copy for copy in copies if copy.exists()]


def retrieve(answers: dict[str, list[str]]) -> dict[str, Callable[..., Any]]:
    def find(query_text: str, k: int = 2) -> Any:
        return [{"id": str(n), "content": text, "score": 0.9} for n, text in enumerate(answers[query_text])]

    return {"retrieve": find, "rerank": lambda query, search_results, cut=0.5: search_results}


@pytest.mark.parametrize("seed", range(60))
def test_the_gate_counts_the_questions_that_were_right_and_are_not_any_more(home: Path, seed: int) -> None:
    chance = random.Random(seed)
    right, wrong = "the right passage", "another one"
    asked = [Question(f"question {n}", (right,) if chance.random() < 0.6 else ()) for n in range(chance.randint(1, 8))]

    def answers() -> dict[str, list[str]]:
        return {one.query: chance.choice([[], [wrong], [right], [wrong, right]]) for one in asked}

    def good(one: Question, texts: list[str]) -> bool:
        return right in texts if one.expect else not texts

    then, now = answers(), answers()
    save(home, "toy", "old", measure(Engine(home, Fakes(**retrieve(then))), "toy", "query", {}, asked))
    done = measure(Engine(home, Fakes(**retrieve(now))), "toy", "query", {}, asked, before=load(home, "toy", "old"))
    lost = sum(good(one, then[one.query]) and not good(one, now[one.query]) for one in asked)
    assert [_outcome(done, allowed) for allowed in range(len(asked) + 1)] == [
        int(lost > allowed) for allowed in range(len(asked) + 1)
    ]


@pytest.mark.parametrize("seed", range(60))
def test_what_is_saved_has_every_question_that_its_pipeline_can_be_asked(home: Path, seed: int) -> None:
    chance = random.Random(seed)
    asked = [Question(f"question {n}", (), "an answer" if n == 0 or chance.random() < 0.6 else None) for n in range(6)]
    pipeline = chance.choice(["query", "full"])
    fitting = [one for one in asked if pipeline == "query" or one.reference]
    judge = {"evaluate": lambda answer, reference, contexts=None: {"overlap": 1.0}}
    check(home, "evaluate", **judge)  # so it is known that it needs a reference
    engine = Engine(home, Fakes(**retrieve({one.query: [] for one in asked}), **judge))
    known = asked[: chance.randint(1, 6)]
    save(home, "toy", "old", measure(engine, "toy", pipeline, {}, known))
    before = chance.choice([None, load(home, "toy", "old")])
    variants = chance.choice([{}, {"judged": Variant(pipeline="full")}])
    without = any(one.reference is None for one in fitting)
    if (before and not set(fitting) <= set(known)) or (variants and without):  # and in no other case
        with pytest.raises(InputError):
            measure(engine, "toy", pipeline, variants, asked, before=before, save_as="new")
        return
    save(home, "toy", "new", measure(engine, "toy", pipeline, variants, asked, before=before, save_as="new"))
    assert load(home, "toy", "new").results.keys() == {one.key for one in fitting}
