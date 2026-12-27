"""A comparison over real worker processes, against a script that calls the toy's functions without Lyra."""

from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from lyra.engine import Engine
from lyra.manifest import load_manifest
from lyra.measure import Row, measure
from lyra.questions import Question
from tests.toy import TOY_ROOT, make_home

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
    home = make_home(tmp_path)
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
    questions = [Question(query, quotes, reference) for query, quotes, reference in SET]
    variants = load_manifest(home / "projects" / "toy.toml").variants
    done = measure(engine, "toy", "cut", variants, questions)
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
