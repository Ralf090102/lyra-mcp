"""A comparison over real worker processes, against a script that calls the toy's functions without Lyra."""

from __future__ import annotations

import json
import os
import random
import shutil
import statistics
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from lyra.answers import Run, kept_runs, read_run
from lyra.engine import Engine
from lyra.judging import Addition, Label, open_judging
from lyra.manifest import Variant, load_manifest
from lyra.measure import Case, Comparison, Row, measure
from lyra.questions import Question
from lyra.results import Saved, load, save
from tests.toy import TOY_ROOT, add_citing, events, make_home
from tests.unit.test_engine import edit
from tests.unit.test_scan import git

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


# --- kept answers ---------------------------------------------------------------------------------------------

MOODY = """
[stages.moody]
kind = "generate"
call = "hooks:moody"
input = { query = "query", documents = "documents" }

[pipelines.moody]
steps = ["retrieve", "move", "moody", "evaluate"]

[variants.more]
args = { move = { about = ["owls", "whales", "moon"] } }
"""
# Never answers twice the same, unless it is told what to say.
MOOD = """

def moody(query, documents=None):
    import json, os
    from pathlib import Path
    from toy.search import count

    home = Path(os.environ["TOY_COUNTER"]).parent
    key = f"{query} {len(documents or [])}"
    if (home / "script.json").exists():
        return json.loads((home / "script.json").read_text("utf-8"))[key]
    count("generate")
    return f"{key}: {(home / 'events.txt').read_text('utf-8').splitlines().count('generate')}"
"""
# Runs a comparison and says each question that it has done.
COMPARE = """
import sys
from pathlib import Path
from lyra.engine import Engine
from lyra.manifest import load_manifest
from lyra.measure import measure
from tests.integration.test_measure_toy import QUESTIONS

home = Path(sys.argv[1])
engine = Engine(home)
variants = load_manifest(home / "projects" / "toy.toml").variants
tell = lambda row, done, of: print(row, done, flush=True)
measure(engine, "toy", "moody", {"more": variants["more"]}, QUESTIONS, progress=tell)
engine.close()
"""


def add_moody(home: Path) -> None:
    for name, more in (("toy.toml", MOVING + MOODY), ("toy_hooks.py", MOVE + MOOD)):
        file = home / "projects" / name
        file.write_text(file.read_text(encoding="utf-8") + more, encoding="utf-8")


def by_number(id: str, answer: str) -> Label:
    """A judge that goes by the number at the end of the answer."""
    number = answer.split()[-1]
    additions = [Addition(words=number, serious=int(number) % 5 == 0)] if int(number) % 3 else []
    return Label(id=id, does="right" if int(number) % 2 else "wrong", words=number, additions=additions)


def judge(home: Path, label: Callable[[str, str], Label] = by_number) -> Run:
    run = read_run(home, "toy", kept_runs(home, "toy")[0])
    judging = open_judging(run)
    shown = [one for number in judging.left for one in judging.show(number)]
    judging.add([label(answer.id, answer.answer) for one in shown for answer in one.answers])
    return run


def test_a_comparison_that_is_killed_ends_as_if_it_never_was(tmp_path: Path) -> None:
    """Killed five times, once right after the first row. Then the answers it got are given again, without a stop."""
    chance = random.Random(6)
    homes = [make_home(tmp_path / name) for name in ("killed", "never")]
    for home in homes:
        add_citing(home)
        add_moody(home)
    killed, never = homes
    stops = sorted([*chance.sample(range(1, 12), 3), 12, 14])
    for stop in [*stops, None]:
        command = [sys.executable, "-c", COMPARE, str(killed)]
        process = subprocess.Popen(command, stdout=subprocess.PIPE, encoding="utf-8", cwd=Path(__file__).parents[2])
        assert process.stdout
        for line in process.stdout:
            row, done = line.split()
            if stop and int(done) + 12 * (row == "more") >= stop:
                time.sleep(chance.random() * 0.01)
                process.kill()
                break
        process.communicate(timeout=60)
    assert process.returncode == 0
    run = judge(killed)
    assert len(run.lines) == 24 and sum(line.reused for line in run.lines.values()) == 9
    calls = events(killed).count("generate")
    assert 12 + 3 <= calls <= 12 + 3 + len(stops)  # what was running at a kill is asked again, and nothing else

    script = {}
    for line in run.lines.values():
        assert line.answer
        script[line.answer.rpartition(":")[0]] = line.answer
    (never / "script.json").write_text(json.dumps(script), encoding="utf-8")
    shown = []
    for home in homes:
        variants = {"more": load_manifest(home / "projects" / "toy.toml").variants["more"]}
        engine = Engine(home)
        try:
            measure(engine, "toy", "moody", variants, QUESTIONS)
            judge(home)
            shown.append(measure(engine, "toy", "moody", variants, QUESTIONS))
        finally:
            engine.close()
    assert events(killed).count("generate") == calls
    one, other = shown
    for row, same in zip(one.rows, other.rows, strict=True):
        assert row.answers and row.answers.right and row.answers.made_up and row.answers.small
        assert replace(row, seconds=None, results={}) == replace(same, seconds=None, results={})
        assert {key: replace(result, seconds=None) for key, result in row.results.items()} == {
            key: replace(result, seconds=None) for key, result in same.results.items()
        }


def commit(home: Path, *begin: tuple[str, ...]) -> None:
    root = load_manifest(home / "projects" / "toy.toml").root
    assert root
    for command in begin:
        git(root, *command)
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-qam", "x")


def test_answers_are_those_of_the_code_as_it_is(engine: Engine, home: Path) -> None:
    """In one process of Lyra's, as in its server: compared, edited, compared, and edited back."""
    commit(home, ("init", "-q"), ("add", "."))
    answer = home.parent / "toy rag" / "toy" / "answer.py"
    original = answer.read_bytes()

    def answers() -> set[str | None]:
        done = measure(engine, "toy", "full", {}, QUESTIONS)
        assert done.run and done.run.asked == 12
        return {line.answer for line in read_run(home, "toy", done.run.id).lines.values()}

    before = answers()
    assert "I don't know." in before and "No idea." not in before
    edit(answer, "I don't know.", "No idea.")
    after = answers()
    assert "No idea." in after and "I don't know." not in after
    asked = events(home).count("generate")
    assert answers() == after and events(home).count("generate") == asked == 24
    answer.write_bytes(original)
    assert answers() == before


def test_a_commit_is_compared_with_what_was_saved_before_it(engine: Engine, home: Path) -> None:
    """The toy says the first passage that it is given, word for word, and that it doesn't know without one."""

    def label(id: str, answer: str) -> Label:
        knows = answer != "I don't know."
        return Label(id=id, does="right" if knows else "not_there", words=answer)

    commit(home, ("init", "-q"), ("add", "."))
    measure(engine, "toy", "full", {}, QUESTIONS)
    judge(home, label)
    save(home, "toy", "old", measure(engine, "toy", "full", {}, QUESTIONS))
    edit(home.parent / "toy rag" / "toy" / "answer.py", "passages[0] if", "passages[0].upper() if")
    commit(home)
    before, asked = load(home, "toy", "old"), events(home).count("generate")
    first = measure(engine, "toy", "full", {}, QUESTIONS, before=before)
    assert events(home).count("generate") == asked + 12
    assert first.run and first.run.judged == 0 and first.commit != before.commit
    judge(home, lambda id, answer: label(id, answer) if not answer.isupper() else Label(id=id, does="wrong"))
    done = measure(engine, "toy", "full", {}, QUESTIONS, before=before)
    then, now = (row.answers for row in done.rows)
    assert then and now and then.right and now.right and events(home).count("generate") == asked + 12
    assert then.right.count == 8 and now.right.count == 0 and done.rows[1].against["right"].verdict == "worse"  # type: ignore[union-attr]
    # The older run stays, since the saved result needs it.
    assert before.answers and set(kept_runs(home, "toy")) == {before.answers.run, first.run.id}


# --- saved results ------------------------------------------------------------------------------------------


@pytest.fixture
def source(tmp_path: Path) -> Path:
    return tmp_path / "toy rag" / "toy" / "search.py"


def saved(engine: Engine, home: Path, name: str = "old") -> Saved:
    """The project as it is, measured while a process of it is running."""
    engine.run_pipeline("toy", "query", {"query": "Do cats purr?"})
    save(home, "toy", name, measure(engine, "toy", "query", {}, QUESTIONS, restart=True))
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
    save(home, "toy", "new", measure(engine, "toy", "query", {}, QUESTIONS, restart=True))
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
    save(home, "toy", "old", measure(engine, "toy", "full", {}, QUESTIONS, restart=True))
    (file,) = (home / "results" / "toy").iterdir()
    text = file.read_text(encoding="utf-8").casefold()
    assert "toy_token" in text and "s3cret" not in text
    texts = [part for query, quotes, reference in SET for part in (query, *quotes, reference) if len(part) > 5]
    texts += ["cats purr", "dogs bark", "fish", "owl", "bayanihan", "cat.txt", '"cat"', str(tmp_path), "events.txt"]
    assert [part for part in texts if part.casefold() in text] == []
