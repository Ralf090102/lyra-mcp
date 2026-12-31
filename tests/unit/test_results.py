"""Saved results: what is in the file, and every way in which saving or loading one is refused.

The comparisons come from the engine with a fake target; `tests/integration/test_measure_toy.py` saves real ones.
"""

from __future__ import annotations

import json
import shutil
from importlib.metadata import version
from pathlib import Path
from typing import Any

import pytest


from lyra.engine import Engine
from lyra.errors import InputError, LyraError, NotFoundError, StageFailed
from lyra.manifest import Variant
from lyra.measure import Comparison, measure
from lyra.questions import Question
from lyra.results import Kept, load, may_save, save, saved_names
from tests.toy import make_home
from tests.unit.test_engine import Fakes
from tests.unit.test_lock import HOME_OF_0_3
from tests.unit.test_measure import FIVE, OPEN, rerank, retrieve


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = make_home(tmp_path)
    manifest = home / "projects" / "toy.toml"
    text = (
        manifest.read_text(encoding="utf-8").replace("k = 3", "k = 2").replace("env = {", 'env = { TOKEN = "s3cret",')
    )
    manifest.write_text(text, encoding="utf-8")
    return home


def compared(home: Path, questions: list[Question] = FIVE, **functions: Any) -> Comparison:
    engine = Engine(home, Fakes(**{"retrieve": retrieve, "rerank": rerank, **functions}))
    return measure(engine, "toy", "query", {"open": OPEN, "env": Variant(env={"MODE": "x"})}, questions)


def test_a_saved_baseline_is_read_as_it_was(home: Path) -> None:
    done = compared(home)
    save(home, "toy", "main", done)
    for stray in ("Main.json", "notes.txt", "a b.json"):
        (home / "results" / "toy" / stray).touch()
    assert saved_names(home, "toy") == ["main"] and saved_names(home, "other") == []
    saved = load(home, "toy", "main")
    baseline = done.rows[0]
    assert (saved.name, saved.lyra, saved.at, saved.commit) == ("main", version("lyra-mcp"), done.at, done.commit)
    assert saved.commit  # the toy lives in this repo
    assert (saved.pipeline, saved.steps) == ("query", ["retrieve", "rerank"])
    assert saved.args == {"retrieve": {"k": 2}, "rerank": {}} == baseline.args
    assert saved.env == ["TOKEN", "TOY_COUNTER"] == baseline.env
    assert saved.results == baseline.results and len(saved.results) == 5


def test_a_saved_file_holds_no_text_and_no_value_of_a_variable(home: Path) -> None:
    questions = [Question("What is alpha?", ("alpha 1234",), "It is a letter"), Question("Who is beta?", ())]
    target = [{"id": "doc-77", "content": "alpha 1234 and more", "score": 0.9, "metadata": {"page": 12345}}]
    save(home, "toy", "main", compared(home, questions, retrieve=lambda query_text, k: target))
    (file,) = (home / "results" / "toy").iterdir()
    text = file.read_text(encoding="utf-8")
    assert '"rerank": 1' in text and '"k": 2' in text and "TOKEN" in text
    for hidden in ("alpha", "letter", "beta", "doc-77", "and more", "12345", "s3cret", str(home), "events.txt"):
        assert hidden not in text, hidden


def test_a_name_is_replaced_only_on_request(home: Path) -> None:
    done = compared(home)
    save(home, "toy", "main", done)
    file = home / "results" / "toy" / "main.json"
    before = file.read_bytes()
    for refuse in (lambda: save(home, "toy", "main", done), lambda: may_save(home, "toy", "main")):
        with pytest.raises(InputError, match="there is a saved result 'main' already"):
            refuse()
    assert file.read_bytes() == before
    fewer = compared(home, FIVE[:2])
    may_save(home, "toy", "main", replace=True)
    save(home, "toy", "main", fewer, replace=True)
    assert len(load(home, "toy", "main").results) == 2
    save(home, "toy", "other", done)
    assert saved_names(home, "toy") == ["main", "other"]
    assert [one.name for one in file.parent.iterdir() if one.suffix != ".json"] == []


@pytest.mark.parametrize("name", ["../toy", "a/b", "", ".", "Main", "a b", "C:x", "main\n", "main.json"])
def test_a_name_never_becomes_another_path(home: Path, name: str) -> None:
    done = compared(home)
    save(home, "toy", "main", done)
    for refuse in (
        lambda: save(home, "toy", name, done, replace=True),
        lambda: may_save(home, "toy", name),
        lambda: load(home, "toy", name),
    ):
        with pytest.raises(InputError, match="lower-case letters, digits, `-` and `_`"):
            refuse()
    assert [path.name for path in (home / "results").rglob("*") if path.is_file()] == ["main.json"]


def test_a_baseline_with_a_failed_question_isnt_saved(home: Path) -> None:
    def sometimes(query_text: str, k: int = 2) -> Any:
        if query_text == "q3":
            raise StageFailed("call", "RuntimeError", "no luck")
        return retrieve(query_text, k)

    done = compared(home, retrieve=sometimes)
    with pytest.raises(LyraError, match="1 question failed.*no luck"):
        save(home, "toy", "main", done)
    assert saved_names(home, "toy") == []


def test_a_variant_that_failed_is_no_hindrance(home: Path) -> None:
    def cautious(query_text: str, k: int = 2) -> Any:
        if k == 3:
            raise StageFailed("call", "RuntimeError", "no luck")
        return retrieve(query_text, k)

    save(home, "toy", "main", compared(home, retrieve=cautious))
    assert len(load(home, "toy", "main").results) == 5


def test_an_unknown_name_lists_the_known_ones(home: Path) -> None:
    with pytest.raises(NotFoundError, match="unknown saved result 'main'. Known: none"):
        load(home, "toy", "main")
    save(home, "toy", "one", compared(home))
    save(home, "toy", "two", compared(home))
    with pytest.raises(NotFoundError, match="unknown saved result 'main'. Known: one, two"):
        load(home, "toy", "main")


@pytest.mark.parametrize(
    ("damage", "expected"),
    [
        (lambda text: text[: len(text) // 2], "can't be read"),
        (lambda text: "", "can't be read"),
        (lambda text: "[]", "can't be read"),
        (lambda text: text.replace('"steps"', '"stops"'), "can't be read.*steps"),
        (lambda text: text.replace('"schema": 1', '"schema": 2'), "newer version of Lyra"),
        (lambda text: text.replace('"schema": 1', '"schema": "x"'), "can't be read.*schema"),
    ],
    ids=["cut off", "empty", "a list", "a field is missing", "newer", "schema"],
)
def test_a_file_that_makes_no_sense_says_why(home: Path, damage: Any, expected: str) -> None:
    save(home, "toy", "main", compared(home))
    save(home, "toy", "other", compared(home))
    file = home / "results" / "toy" / "main.json"
    file.write_text(damage(file.read_text(encoding="utf-8")), encoding="utf-8")
    with pytest.raises(LyraError, match=f"(?s)saved result 'main'.*{expected}.*Known: main, other"):
        load(home, "toy", "main")


def test_a_result_that_cant_be_written(home: Path) -> None:
    done = compared(home)
    (home / "results").write_text("a file in the folder's place", encoding="utf-8")
    with pytest.raises(LyraError, match="can't be written"):
        save(home, "toy", "main", done)
    assert len(done.rows) == 3 and done.rows[0].found  # the caller still has the comparison


def test_the_file_is_plain_json(home: Path) -> None:
    save(home, "toy", "main", compared(home))
    data = json.loads((home / "results" / "toy" / "main.json").read_text(encoding="utf-8"))
    assert list(data) == [
        "schema",
        "at",
        "lyra",
        "commit",
        "pipeline",
        "steps",
        "args",
        "env",
        "results",
        "answers",
        "facts",
    ]
    first = data["results"][FIVE[1].key]
    assert (first["ranks"], first["documents"], first["characters"]) == ({"retrieve": 2, "rerank": 2}, 2, 24)


# --- the answers behind a result --------------------------------------------------------------------------------


def test_a_result_says_where_its_answers_are(home: Path) -> None:
    answering = {"generate": lambda query, documents=None: "an answer", "evaluate": lambda **given: {"n": 1}}
    engine = Engine(home, Fakes(retrieve=retrieve, rerank=rerank, **answering))
    asked = [Question("q1", ("Alpha 1",), "a reference")]
    done = measure(engine, "toy", "full", {}, asked)
    save(home, "toy", "main", done)
    assert done.run and load(home, "toy", "main").answers == Kept(run=done.run.id, row="baseline", runs=1)
    now = measure(engine, "toy", "full", {}, asked, before=load(home, "toy", "main"))
    save(home, "toy", "next", now)
    assert now.run and load(home, "toy", "next").answers == Kept(run=now.run.id, row="now", runs=1)
    save(home, "toy", "other", compared(home))
    assert load(home, "toy", "other").answers is None


def test_a_result_of_lyra_0_3_can_be_read(tmp_path: Path) -> None:
    """The fixture was written by 0.3.0 itself."""
    shutil.copytree(HOME_OF_0_3, tmp_path, dirs_exist_ok=True)
    old = load(tmp_path, "toy", "old")
    assert (old.lyra, old.answers, old.pipeline, len(old.results)) == ("0.3.0", None, "full", 3)


@pytest.mark.parametrize("run", ["../x", "..\\x", "C:/x", "", "20261231-120000-abcd/../../x"])
def test_a_result_that_points_to_no_run_is_refused(home: Path, run: str) -> None:
    save(home, "toy", "main", compared(home))
    file = home / "results" / "toy" / "main.json"
    data = json.loads(file.read_text(encoding="utf-8")) | {"answers": {"run": run, "row": "baseline", "runs": 1}}
    file.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(InputError, match=r"'main' can't be read: answers\.run"):
        load(home, "toy", "main")
