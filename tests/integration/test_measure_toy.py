"""A comparison over real worker processes, against a script that calls the toy's functions without Lyra."""

from __future__ import annotations

import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from lyra.engine import Engine
from lyra.manifest import Variant, load_manifest
from lyra.measure import Case, Comparison, Row, measure
from lyra.questions import Question
from lyra.results import Saved, load, save
from tests.toy import TOY_ROOT, add_citing, events, make_home
from tests.unit.test_engine import edit

MORE = """
[stages.strict]
kind = "rerank"
call = "toy.strict:rerank"
input = { query = "query", documents = "search_results" }
args = { top_k = 1 }

[pipelines.cut]
steps = ["retrieve", "strict"]

[variants.one]
args = { retrieve = { k = 1 } }

[variants.plain]
pipeline = "query"

[variants.answers]
pipeline = "full"

[variants.picky]
env = { TOY_CUTOFF = "0.45" }
"""
CAT, DOG = "a purr can also calm a cat", "A dog learns its name within days."
FISH, OWL, HELP = "their eyes open", "Owls turn their heads", "ang BAYANIHAN ay pagtutulungan"
SET: list[tuple[str, tuple[str, ...], str]] = [
    ("Do cats purr or do dogs bark?", (CAT,), "Cats purr when they are happy"),
    ("When does a dog learn its name?", (DOG,), "Within days"),
    ("Do fish sleep with their eyes open?", (FISH,), "Yes"),
    ("Do owls turn their eyes?", (OWL,), "They turn their heads"),
    ("Ano ang bayanihan?", (HELP,), "Pagtutulungan ng magkakapitbahay"),
    ("Can a purr calm a hurt cat?", (CAT, "no such words"), "Yes"),
    ("Who barks at strangers?", (DOG,), "Dogs"),
    ("What turns its heads?", (FISH, OWL), "Owls"),
    ("How do whales breathe?", (), "Nobody knows"),
    ("Is the moon happy?", (), "Nobody knows"),
    ("What does a cat cost?", (), "Nobody knows"),
    ("xyzzy", (), "Nobody knows"),
]

QUESTIONS = [Question(query, quotes, reference) for query, quotes, reference in SET]

# Runs in a process of its own, with nothing of Lyra: the toy's functions, called one after the other.
SCRIPT = """
import json, sys
from toy.answer import Config, Generator, evaluate
from toy.search import Reranker, Retriever
from toy.strict import rerank as strict

row, questions = json.load(sys.stdin)
answers = []
for query, quotes, reference in questions:
    hits, _ = Retriever().query(query, k=1 if row == "one" else 3)
    first = [{"id": h.document_id, "content": h.content, "score": h.score, "metadata": h.metadata} for h in hits]
    last = Reranker().rerank(query, first) if row in ("plain", "answers") else strict(query, first, 1)
    scores = {}
    if row == "answers":
        answer = Generator(Config()).generate(query, [d["content"] for d in last]).answer
        scores = {k: v for k, v in evaluate(answer, reference, last).items() if k != "judge"}
    answers.append([[d["content"] for d in first], [d["content"] for d in last], scores])
print(json.dumps(answers))
"""


def by_hand(row: str) -> dict[str, Any]:
    env = {**os.environ, "PYTHONPATH": str(TOY_ROOT), "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    env |= {"TOY_CUTOFF": "0.45"} if row == "picky" else {}
    given = json.dumps([row, SET])
    done = subprocess.run(
        [sys.executable, "-c", SCRIPT], input=given, env=env, capture_output=True, check=True, encoding="utf-8"
    )
    answers = json.loads(done.stdout.splitlines()[-1])  # the toy prints too

    def place(texts: list[str], quotes: tuple[str, ...]) -> int:  # the toy's texts need no forgiving comparison
        return next((n for n, text in enumerate(texts, 1) if any(q.lower() in text.lower() for q in quotes)), 0)

    asked = [(place(first, q), place(last, q)) for (_, q, _), (first, last, _) in zip(SET, answers, strict=True) if q]
    names = answers[0][2]
    return {
        "found": sum(last > 0 for _, last in asked),
        "found_after": [sum(first > 0 for first, _ in asked), sum(last > 0 for _, last in asked)],
        "rank": statistics.fmean(1 / last if last else 0 for _, last in asked),
        "silent": sum(not last for (_, q, _), (_, last, _) in zip(SET, answers, strict=True) if not q),
        "documents": statistics.fmean(len(last) for _, last, _ in answers),
        "characters": statistics.fmean(sum(map(len, last)) for _, last, _ in answers),
        "scores": {name: statistics.fmean(scores[name] for *_, scores in answers) for name in names},
    }


def as_numbers(row: Row) -> dict[str, Any]:
    assert row.found and row.silent and row.found.of == 8 and row.silent.of == 4
    return {
        "found": row.found.count,
        "found_after": list(row.found_after.values()),
        "rank": pytest.approx(row.rank),
        "silent": row.silent.count,
        "documents": pytest.approx(row.documents),
        "characters": pytest.approx(row.characters),
        "scores": {name: pytest.approx(mean.value) for name, mean in row.scores.items()},
    }


@pytest.fixture
def home(tmp_path: Path) -> Path:
    root = tmp_path / "toy rag"  # a copy, so that a test can change it
    shutil.copytree(TOY_ROOT, root, ignore=shutil.ignore_patterns("__pycache__"))
    home = make_home(tmp_path, root)
    manifest = home / "projects" / "toy.toml"
    manifest.write_text(manifest.read_text(encoding="utf-8") + MORE, encoding="utf-8")
    return home


@pytest.fixture
def engine(home: Path) -> Iterator[Engine]:
    engine = Engine(home)
    yield engine
    engine.close()


def test_a_comparison_gives_what_the_toys_own_functions_give(engine: Engine, home: Path) -> None:
    began = time.monotonic()
    variants = load_manifest(home / "projects" / "toy.toml").variants
    done = measure(engine, "toy", "cut", variants, QUESTIONS)
    assert time.monotonic() - began < 20
    assert [row.name for row in done.rows] == ["baseline", "one", "plain", "answers", "picky"]
    assert [row.failed for row in done.rows] == [0] * 5, [row.error for row in done.rows]

    rows = {row.name: row for row in done.rows}
    expected = {name: by_hand(name) for name in rows}
    for name, row in rows.items():
        assert expected[name] == as_numbers(row), name
    # The settings differ, or agreeing on them would mean little.
    assert len({(row["found"], row["silent"], round(row["characters"])) for row in expected.values()}) == 4
    assert rows["picky"].silent and rows["baseline"].silent
    assert rows["picky"].silent.count > rows["baseline"].silent.count
    # What `generate` returns are previews: the found ones are those of the reranker before it.
    assert rows["answers"].found == rows["plain"].found
    assert list(rows["answers"].found_after) == ["retrieve", "rerank"]
    assert set(rows["answers"].scores) == {"overlap", "context_chars"}
    assert rows["baseline"].seconds is not None and rows["picky"].seconds is not None


# --- answers --------------------------------------------------------------------------------------------------

MOVING = """
[stages.move]
kind = "rerank"
call = "hooks:move"
input = { query = "query", documents = "documents" }

[pipelines.asked]
steps = ["retrieve", "move", "cite", "evaluate"]
"""
MOVE = """

def move(query, documents, more=0, about=()):
    moved = [{**document, "score": document["score"] + more} for document in documents]
    extra = {"id": "extra", "content": "Nothing.", "score": 0.0, "metadata": {"source": "extra.txt"}}
    return moved + [extra] * any(word in query for word in about)
"""
DOG_FILE = "[From: dog.txt]\nDogs bark at strangers. A dog learns its name within days."


@pytest.fixture
def asked(engine: Engine, home: Path) -> Engine:
    add_citing(home)
    for name, more in (("toy.toml", MOVING), ("toy_hooks.py", MOVE)):
        file = home / "projects" / name
        file.write_text(file.read_text(encoding="utf-8") + more, encoding="utf-8")
    return engine


def test_what_the_toys_model_was_given_reaches_lyra_as_it_was(asked: Engine) -> None:
    run = asked.run_pipeline("toy", "cited", {"query": "Who barks at strangers?", "reference": "Dogs"})
    answer = run.steps[2]
    assert answer.given == answer.output.given == [DOG_FILE]
    assert answer.output.answer == DOG_FILE  # the toy's model says the first passage it is given
    asked.run_pipeline("toy", "full", {"query": "Who barks at strangers?", "reference": "Dogs"})
    plain = asked.run_pipeline("toy", "full", {"query": "Who barks at strangers?", "reference": "Dogs"}).steps[2]
    assert (plain.given, plain.output.given) == ([DOG_FILE.partition("\n")[2]], None)


@pytest.mark.parametrize(
    ("variant", "again"),
    [
        (Variant(args={"move": {"about": ["owls", "whales", "moon"]}}), 3),
        (Variant(args={"move": {"more": 0}}), 0),
        (Variant(args={"move": {"more": 0.25}}), 10),  # the same texts with other scores; two questions find none
        (Variant(args={"cite": {"style": "plain"}}), 12),
        (Variant(env={"TOY_CUTOFF": "0.45"}), 12),
    ],
    ids=["three questions", "none", "scores", "an argument", "an environment"],
)
def test_the_model_is_asked_only_where_something_has_changed_for_it(
    asked: Engine, home: Path, variant: Variant, again: int
) -> None:
    done = measure(asked, "toy", "asked", {"v": variant}, QUESTIONS)
    seen = events(home)
    assert (seen.count("generate"), seen.count("evaluate"), seen.count("query")) == (12 + again, 24, 24)
    assert [row.failed for row in done.rows] == [0, 0] and done.rows[1].scores["overlap"].of == 12
    assert not any("judged" in note for note in done.notes)


# --- saved results ------------------------------------------------------------------------------------------


@pytest.fixture
def source(tmp_path: Path) -> Path:
    return tmp_path / "toy rag" / "toy" / "search.py"


def saved(engine: Engine, home: Path, name: str = "old") -> Saved:
    """The project as it is, measured while a process of it is running."""
    engine.run_pipeline("toy", "query", {"query": "Do cats purr?"})
    save(home, "toy", name, measure(engine, "toy", "query", {}, QUESTIONS, fresh=True))
    return load(home, "toy", name)


def ranks(result: Saved | Row) -> list[dict[str, int | None]]:
    return [result.results[question.key].ranks for question in QUESTIONS]


def against(engine: Engine, before: Saved) -> Comparison:
    engine.run_pipeline("toy", "query", {"query": "Do cats purr?"})
    return measure(engine, "toy", "query", {}, QUESTIONS, before=before)


def test_a_result_compared_with_itself(engine: Engine, home: Path) -> None:
    old = saved(engine, home)
    done = against(engine, old)
    assert (done.baseline.won, done.baseline.lost) == ([], []) and ranks(done.baseline) == ranks(old)
    assert done.commit == old.commit and not any(" then, " in note for note in done.notes)


def test_a_question_that_a_change_of_the_code_loses(engine: Engine, home: Path, source: Path) -> None:
    old = saved(engine, home)
    edit(source, "Fish sleep with their eyes open.", "Fish sleep.")
    done = against(engine, old)
    assert done.baseline.lost == [Case("Do fish sleep with their eyes open?", "found", "retrieve never found it")]
    assert done.baseline.won == [] and [row.name for row in done.rows] == ["before", "now"]


def test_saving_measures_the_code_as_it_is_now(engine: Engine, home: Path, source: Path) -> None:
    old = saved(engine, home, "old")
    engine.run_pipeline("toy", "query", {"query": "Do cats purr?"})
    started = events(home).count("build retriever")
    edit(source, "Owls turn their heads", "Owls move their heads")
    save(home, "toy", "new", measure(engine, "toy", "query", {}, QUESTIONS, fresh=True))
    new = load(home, "toy", "new")
    assert events(home).count("build retriever") == started + 1
    owls = QUESTIONS[3].key
    # The reranker puts the shorter passage about fish first.
    assert old.results[owls].ranks == {"retrieve": 1, "rerank": 2}
    assert new.results[owls].ranks == {"retrieve": None, "rerank": None}


def test_a_passage_cut_in_two_is_told_from_one_that_is_gone(engine: Engine, home: Path, source: Path) -> None:
    old = saved(engine, home)
    edit(source, "strangers. A dog learns its name", 'strangers. A dog learns",\n    "dog-2": "its name')
    done = against(engine, old)
    lost = [case.query for case in done.baseline.lost]
    assert lost == ["When does a dog learn its name?", "Who barks at strangers?"]
    (note,) = [note for note in done.notes if "cut in two" in note and "`before`" in note]
    assert all(f'"{query}"' in note for query in lost) and "shorter" in note


def test_a_saved_file_gives_nothing_away(engine: Engine, home: Path, source: Path, tmp_path: Path) -> None:
    edit(home / "projects" / "toy.toml", "env = {", 'env = { TOY_TOKEN = "s3cret-value",')
    save(home, "toy", "old", measure(engine, "toy", "full", {}, QUESTIONS, fresh=True))
    (file,) = (home / "results" / "toy").iterdir()
    text = file.read_text(encoding="utf-8").casefold()
    assert "toy_token" in text and "s3cret" not in text
    texts = [part for query, quotes, reference in SET for part in (query, *quotes, reference) if len(part) > 5]
    texts += ["cats purr", "dogs bark", "fish", "owl", "bayanihan", "cat.txt", '"cat"', str(tmp_path), "events.txt"]
    assert [part for part in texts if part.casefold() in text] == []
