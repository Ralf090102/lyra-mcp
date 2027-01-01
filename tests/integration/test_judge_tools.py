"""Judging over MCP: a real server and a real worker, the SDK's client, and a made-up judge that labels by the capitals of
an answer. What a model makes of the tools' descriptions, these tests can't say.
"""

from __future__ import annotations

import json
import os
import re
import signal
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from mcp_types import CallToolResult

from lyra.questions import Question, add_questions
from tests.integration.test_measure_toy import SET
from tests.integration.test_stdio import (
    WIDE,
    Connect,
    Session,
    ask,
    connect,
    contents,
    extend,
    plain_server,
    text,
    told,
)
from tests.toy import events, make_home
from tests.unit.test_cli import lyra as command
from tests.unit.test_process import wait_for

__all__ = ["connect"]
pytestmark = pytest.mark.timeout(240)

LOUD = {"generate": {"style": "loud"}}
Judge = Callable[[str, str], dict[str, Any]]


def right(id: str, answer: str) -> dict[str, Any]:
    return {"id": id, "does": "right", "words": answer}


def wrong(id: str, answer: str) -> dict[str, Any]:
    return {"id": id, "does": "wrong"}


def by_capitals(id: str, answer: str) -> dict[str, Any]:
    """Of an answer in capitals, that something serious is made up."""
    if answer == "I don't know.":
        return {"id": id, "does": "not_there", "words": answer}
    more = {"additions": [{"words": answer, "serious": True}]} if answer.isupper() else {}
    return right(id, answer) | more


def labels(batch: dict[str, Any], label: Judge = by_capitals) -> list[dict[str, Any]]:
    return [label(one["id"], one["answer"]) for item in batch["items"] for one in item["answers"]]


def numbers(batches: str) -> list[int]:
    """`1-3, 5` in full."""
    spans = [part.split("-") for part in batches.split(", ")]
    return [number for span in spans for number in range(int(span[0]), int(span[-1]) + 1)]


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """The toy with twelve questions, one of them with a fact."""
    home = make_home(tmp_path)
    questions = [Question(query, quotes, reference) for query, quotes, reference in SET]
    questions[0] = replace(questions[0], facts=("purr",))
    add_questions(home / "questions" / "toy.toml", questions)
    return home


def compare(lyra: Session, **more: Any) -> dict[str, Any]:
    return lyra.data("compare", **{"project": "toy", "pipeline": "full", **more})


def judge(lyra: Session, label: Judge = by_capitals) -> dict[str, Any]:
    """Every batch, one after the other, and what the last call returned."""
    while True:
        batch = lyra.data("next_answers", project="toy")
        done = lyra.data("judge_answers", project="toy", labels=labels(batch, label))
        if not done.get("waiting"):
            return done


def test_from_the_comparison_to_the_verdict(connect: Connect, home: Path) -> None:
    lyra = connect(home)
    first = compare(lyra, args={"loud": LOUD, "wide": WIDE})
    waiting = first["answers"]
    assert waiting["waiting"] > 12 and numbers(waiting["batches"]) == list(
        range(1, len(numbers(waiting["batches"])) + 1)
    )
    assert waiting["next"].startswith("Judge them now, without asking. Best in fresh agents")
    assert all("right" not in row and "made_up" not in row and row["found"] for row in first["rows"])
    assert "page" not in first and first["rows"][0]["facts"].startswith("0 of 1 ")
    set_of = home / "questions" / "toy.toml"
    set_of.write_text(set_of.read_text(encoding="utf-8").replace('facts = ["purr"]', 'facts = ["bark"]'), "utf-8")

    seen, left = [], waiting["waiting"]
    while left:
        batch = lyra.data("next_answers", project="toy")
        seen.append(json.dumps(batch))
        assert batch["rules"].startswith("You get questions") and batch["waiting"] == left
        assert all({"question", "expected", "answers", "given"} == item.keys() for item in batch["items"])
        done = lyra.data("judge_answers", project="toy", labels=labels(batch))
        assert done["labelled"] == len(labels(batch)) and "left_out" not in done
        left -= done["labelled"]
        assert done.get("waiting", 0) == left and ("comparison" in done) == (not left)
    asked = events(home)

    shown = command(home, "answers", "toy", "--json")
    assert shown.returncode == 0, shown.stderr
    whole = json.loads(shown.stdout)
    last = done["comparison"]
    rows = json.loads(json.dumps(last["rows"]))
    assert rows[0]["facts"].startswith("1 of 1 ")  # facts can be corrected without asking again
    assert [row.pop("args") for row in rows][1:] == [LOUD, WIDE]
    assert all(row.pop("seconds") >= 0 for row in rows)
    assert rows == [told(row) for row in whole["rows"]]
    assert rows[1]["verdicts"]["made_up"].startswith("worse: 0 won, ") and rows[1]["made_up"] and rows[1]["right"]
    assert last["page"] == whole["run"]["page"] and Path(last["page"]).is_file()
    assert last["notes"] == whole["notes"] and "answers" not in last

    again = compare(lyra, args={"loud": LOUD, "wide": WIDE})
    assert events(home) == asked and "nothing was asked" in again["notes"][0]
    assert {**again, "notes": again["notes"][1:]} == last

    # Whoever judged can't tell which setting an answer came from: the names are nowhere, nor is the run's.
    run = whole["run"]["id"]
    texts = "".join(seen).replace(json.dumps(batch["rules"]), "")
    for name in (
        "baseline",
        "loud",
        "wide",
        "retrieve",
        "rerank",
        "generate",
        "evaluate",
        "style",
        "top_k",
        "full",
        run,
    ):
        assert not re.search(rf"\b{name}\b", texts), name


def test_a_batch_that_is_labelled_in_part_comes_again_with_the_rest(connect: Connect, home: Path) -> None:
    lyra = connect(home)
    compare(lyra)
    first = lyra.data("next_answers", project="toy")
    some = labels(first)
    half = some[: len(some) // 2]
    done = lyra.data("judge_answers", project="toy", labels=half)
    assert done == {
        "project": "toy",
        "labelled": len(half),
        "waiting": first["waiting"] - len(half),
        "batches": first["batches"],
    }
    again = lyra.data("next_answers", project="toy", batch=first["batch"])
    assert (first["batch"], numbers(first["batches"])[0]) == (1, 1) and len(numbers(first["batches"])) > 1
    assert labels(again) == some[len(half) :] and again == lyra.data("next_answers", project="toy")
    # A call that is sent again, since its answer got lost, changes nothing.
    repeated = lyra.data("judge_answers", project="toy", labels=[wrong(one["id"], "") for one in half])
    assert repeated == {**done, "labelled": 0, "left_out": [one["id"] for one in half]}

    lyra.data("judge_answers", project="toy", labels=labels(again))
    assert lyra.data("next_answers", project="toy", batch=1)["notes"] == ["every answer in batch 1 has its label"]
    assert lyra.data("next_answers", project="toy")["batch"] == 2
    judge(lyra)
    asked, files = events(home), contents(home)
    nothing = lyra.data("next_answers", project="toy")
    assert nothing.keys() == {"project", "notes"} and "no answer waits for a label" in nothing["notes"][0]
    assert "`lyra answers toy`" in nothing["notes"][0]
    assert lyra.data("next_answers", project="toy", batch=1) == nothing
    assert events(home) == asked and contents(home) == files


def test_the_user_overrules_a_label(connect: Connect, home: Path) -> None:
    """All they have is the id on the page."""
    lyra = connect(home)
    compare(lyra, args={"loud": LOUD})
    judged = judge(lyra)["comparison"]
    page = Path(judged["page"])
    before = page.read_text(encoding="utf-8")
    ids = dict.fromkeys(re.findall(r'<p class="id"><code>(\w+)</code>, by the judge', before))
    items = [lyra.data("next_answers", project="toy", item=one) for one in ids]
    loud = [one for one in items if one["label"].get("additions")]
    many = int(judged["rows"][1]["made_up"].split()[0])
    assert many == len(loud) > 1
    assert loud[0].keys() == {"project", "items", "label"}
    [answer] = loud[0]["items"][0]["answers"]
    assert loud[0]["label"] == {**by_capitals(answer["id"], answer["answer"]), "by": "judge"}

    label = right(answer["id"], answer["answer"])
    assert lyra.data("judge_answers", project="toy", labels=[label])["left_out"] == [answer["id"]]  # a judge can't
    done = lyra.data("judge_answers", project="toy", labels=[label], by_user=True)
    assert done["labelled"] == 1 and "left_out" not in done
    after = done["comparison"]
    assert after["rows"][1]["made_up"].startswith(f"{many - 1} of ")
    assert [note for note in after["notes"] if "1 of the labels is the user's own" in note]
    assert lyra.data("next_answers", project="toy", item=answer["id"])["label"] == {**label, "by": "user"}
    now = page.read_text(encoding="utf-8")
    assert after["page"] == str(page) and f"<code>{answer['id']}</code>, by you" not in before
    assert (f"{many} of 12" in before, f"{many - 1} of 12" in now) == (True, True)
    assert f"{many - 1} of 12" in command(home, "answers", "toy").stdout


def test_what_is_refused_changes_nothing(connect: Connect, home: Path) -> None:
    other = home / "projects" / "other.toml"
    other.write_text(
        (home / "projects" / "toy.toml").read_text(encoding="utf-8").replace('"toy"', '"other"', 1), "utf-8"
    )
    add_questions(home / "questions" / "other.toml", [Question("Do dogs bark?", ("Dogs bark",), "Yes")])
    lyra = connect(home)
    for tool, given in (("next_answers", {}), ("judge_answers", {"labels": []})):
        assert "toy has no answers to judge: `compare` asks for them" in lyra.error(tool, project="toy", **given)

    compare(lyra)
    old = labels(lyra.data("next_answers", project="toy"))
    lyra.data("compare", project="other", pipeline="full")
    others = labels(lyra.data("next_answers", project="other"))
    judge(lyra)
    compare(lyra, fresh=True)
    now = labels(lyra.data("next_answers", project="toy"))
    asked, files = events(home), contents(home)
    good, bad = now[0], {**now[1], "words": "no such words"}
    for given, expected in [
        ([good, *others], f"{others[0]['id']}: there is no such answer"),
        ([good, old[0]], f"{old[0]['id']}: there is no such answer"),
        ([good, bad], f'{bad["id"]}: the answer has no "no such words"'),
        ([good, good], f"{good['id']}: it is in the call twice"),
        ([good, {**bad, "does": "maybe"}], "labels.1.does"),
        ([good, {"id": bad["id"], "does": "wrong", "addition": []}], "labels.1.addition"),
        ([{"id": f"x{number}", "does": "wrong"} for number in range(10_000)], "x7: there is no such answer"),
        ([{"id": f"x{number}"} for number in range(10_000)], "labels.7.does"),
    ]:
        told = lyra.error("judge_answers", project="toy", labels=given)
        assert expected in told and len(told) < 8100, (expected, told[:500])
    questions = home / "questions" / "toy.toml"
    whole = questions.read_bytes()
    questions.write_bytes(b"[[questions]]\nquery = 1\n")  # the comparison would need them, once all are labelled
    assert "toy.toml" in lyra.error("judge_answers", project="toy", labels=[good])
    questions.write_bytes(whole)
    batches = numbers(lyra.data("next_answers", project="toy")["batches"])
    for given, expected in [
        ({"batch": len(batches) + 1}, f"there is no batch {len(batches) + 1}, only {len(batches)} of them"),
        ({"batch": 0}, "there is no batch 0"),
        ({"item": others[0]["id"]}, "there is no answer"),
        ({"item": good["id"], "part": 2}, "has no part 2"),
        ({"part": 2}, "`part` goes with `item`"),
        ({"item": good["id"], "batch": 1}, "not both"),
        ({"project": "../toy"}, "unknown project '../toy'"),
        ({"run": "x"}, "no argument `run`"),
    ]:
        told = lyra.error("next_answers", **{"project": "toy", **given})
        assert expected in told, (given, told)
    for given, expected in [
        ({"runs": 0}, "greater than or equal to 1"),
        ({"runs": 11}, "less than or equal to 10"),
        ({"runs": 2, "pipeline": "query"}, "`runs` is for pipelines that answer"),
    ]:
        told = lyra.error("compare", **{"project": "toy", "pipeline": "full", **given})
        assert expected in told, (given, told)
    assert events(home) == asked and contents(home) == files


def test_three_judges_at_once(connect: Connect, home: Path) -> None:
    """Two in one session, as fresh agents are, and one in another. Each has its own batches, and one of them says
    everything twice."""
    one, other = connect(home), connect(home)
    first = compare(one, args={"loud": LOUD, "wide": WIDE}, runs=2)["answers"]
    batches = numbers(first["batches"])
    assert len(batches) >= 3
    shares = [batches[number::3] for number in range(3)]
    seen = [[labels(one.data("next_answers", project="toy", batch=batch)) for batch in share] for share in shares]
    calls = [
        session.start("judge_answers", project="toy", labels=some)
        for session, share, times in zip((one, one, other), seen, (1, 2, 1), strict=True)
        for some in share
        for _ in range(times)
    ]
    results = [call.result(60) for call in calls]
    assert not [result for result in results if result.is_error]
    done = [result.structured_content or {} for result in results]
    assert sum(one["labelled"] for one in done) == first["waiting"]
    assert sum(len(one.get("left_out", [])) for one in done) == sum(map(len, seen[1]))
    [labelled] = (home / "answers" / "toy").glob("*/labels.jsonl")
    kept = [label["id"] for line in labelled.read_text("utf-8").splitlines() for label in json.loads(line)["labels"]]
    assert len(kept) == len(set(kept)) == first["waiting"]
    assert [one for one in done if "comparison" in one] and all("right" in row for row in done_rows(done))


def done_rows(done: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [row for one in done if "comparison" in one for row in one["comparison"]["rows"]]


def slow(home: Path, code: str) -> None:
    """The toy's generator does this first."""
    hooks = home / "projects" / "toy_hooks.py"
    text = hooks.read_text(encoding="utf-8")
    assert text.count("    generator =") == 1
    first = f"    import pathlib, time\n    {code}\n    generator ="
    hooks.write_text(text.replace("    generator =", first), encoding="utf-8")


def test_the_same_call_goes_on_when_time_was_over(connect: Connect, home: Path) -> None:
    """The generator waits while there is a file for the number of answers so far, until the time is over."""
    counted = f"home = pathlib.Path({str(home)!r}); events = home / 'events.txt'"
    slow(
        home,
        f"{counted}; stop = home / f'stop{{events.read_text().split().count(chr(103) + 'enerate')}}'\n"
        "    while stop.exists(): time.sleep(0.02)",
    )
    lyra, given = connect(home), {"args": {"loud": LOUD}, "save": "then"}

    def until(answers: int, limit_s: float) -> dict[str, Any]:
        """Time is over in the middle of the next answer, which is still kept."""
        stop = home / f"stop{answers}"
        stop.touch()
        call = lyra.start("compare", project="toy", pipeline="full", limit_s=limit_s, **given)
        wait_for(lambda: events(home).count("generate") == answers and events(home)[-1:] == ["rerank"], 60)
        there = time.monotonic()
        wait_for(lambda: time.monotonic() > there + limit_s, limit_s + 5)
        stop.unlink()
        return call.result(60).structured_content or {}

    first = until(0, 3)
    assert first.keys() == {"project", "pipeline", "questions", "without_an_answer", "unfinished", "notes"}
    each = first["unfinished"].pop("seconds_each")
    assert first["unfinished"] == {"rows": ["baseline", "loud"], "asked": 1, "of": 24} and each > 3
    assert "nothing was saved as 'then'" in first["notes"][0] and "3 s were over after 1 of" in first["notes"][-1]
    assert "the same comparison goes on from there" in first["notes"][-1]
    assert not [note for note in first["notes"] if "without" in note]
    second = until(12, 5)  # the project as it is was done, and is saved without the variants
    assert second["unfinished"]["asked"] == 13 and [row["name"] for row in second["rows"]] == ["baseline"]
    assert second["saved"] == "then" and "without `save`" in second["notes"][0]
    assert "has 13 of 24 answers. The same `compare` goes on with it" in lyra.error("next_answers", project="toy")
    del given["save"]
    last = compare(lyra, **given)
    assert "unfinished" not in last and len(last["rows"]) == 2
    assert events(home).count("generate") == 24  # none was asked for twice

    judge(lyra)
    anew = compare(lyra, args={"loud": LOUD}, fresh=True, limit_s=0.001)
    assert anew["unfinished"] == {"rows": ["baseline", "loud"], "asked": 0, "of": 24}
    assert "without `fresh`" in anew["notes"][0]
    told = lyra.data("next_answers", project="toy")["notes"]
    assert "no answer waits" in told[0] and "these are of an older comparison" in told[1]


def test_a_cancelled_or_killed_comparison_goes_on(connect: Connect, home: Path) -> None:
    """The ninth question of each row waits in the generator until there is a file."""
    slow(home, f"while 'whales' in query and not pathlib.Path({str(home)!r}, style).exists(): time.sleep(0.02)")

    def waits(after: int) -> bool:
        return events(home).count("generate") == after and events(home)[-1] == "rerank"

    lyra, given = connect(home), {"args": {"loud": LOUD}}
    call = lyra.start("compare", project="toy", pipeline="full", **given)
    wait_for(lambda: waits(8), 60)
    call.cancel()
    (home / "plain").touch()
    wait_for(lambda: "9 of 24 answers" in text(lyra.call("next_answers", project="toy")), 30)
    with plain_server(home) as (server, pid):
        wait_for(lambda: not lyra.call("stop_project", project="toy").is_error, 30)
        ask(server, 1, "compare", project="toy", pipeline="full", **given)
        wait_for(lambda: waits(12 + 8), 60)
        os.kill(pid, signal.SIGTERM if os.name == "nt" else signal.SIGKILL)
    (home / "loud").touch()
    last = compare(lyra, **given)
    assert "went on with the run" in last["notes"][0] and "20 of 24 answers were there" in last["notes"][0]
    assert "unfinished" not in last and len(last["rows"]) == 2 and last["answers"]


LONG = """

def tell(query, documents=None, style="plain"):
    number, kind = query.split()[1:3]
    word = {"latin": "a word and ", "chinese": "\u5e72\u676f\u548c\u5e78\u798f\u7684\u4e00\u5929\u3002", "huge": "a word and "}[kind]
    size = 100_000 if kind == "huge" else 1_000
    given = [(f"Passage {place} for {number}: " + word * size)[:size] for place in range(1 if kind == "huge" else 5)]
    return {"answer": f"It is {number}, {style}. " + word * 20, "given": given}
"""
LONG_STAGE = """
[stages.tell]
kind = "generate"
call = "hooks:tell"
input = { query = "query" }
output = { given = "given" }

[pipelines.long]
steps = ["retrieve", "tell"]
"""


def tokens(text: str) -> float:
    """More than any text of these costs a model."""
    latin = sum(sign < "\u0250" for sign in text)
    return latin / 2.5 + (len(text) - latin) * 2


def judge_long_ones(lyra: Session, home: Path, questions: list[str], *styles: str) -> dict[str, Any]:
    """Compare and judge, with every result under the limit. Returns what was seen on the way."""
    add_questions(home / "questions" / "toy.toml", [Question(one, ("no such words",)) for one in questions])
    args = {style: {"tell": {"style": style}} for style in styles}
    done, seen = lyra.call("compare", project="toy", pipeline="long", args=args), []

    def look(result: CallToolResult) -> dict[str, Any]:
        assert not result.is_error and result.structured_content, text(result)
        assert tokens(text(result)) < 25_000
        seen.append(len(text(result)))
        return result.structured_content

    compared = look(done)
    first, batches = seen[0], numbers(compared["answers"]["batches"])
    for batch in batches:
        waiting = look(lyra.call("next_answers", project="toy", batch=batch))
        given = []
        for item in waiting["items"]:
            codes = [item["code"]] if "code" in item else []
            for part in range(2, int(item["part"].split()[2].rstrip(".")) + 1) if codes else []:
                more = look(lyra.call("next_answers", project="toy", item=item["answers"][0]["id"], part=part))
                codes.append(more["items"][0]["code"])
            given += [right(one["id"], one["answer"]) | {"parts": codes} for one in item["answers"]]
        judged = lyra.call("judge_answers", project="toy", labels=given)
        look(judged)
    compared = (judged.structured_content or {})["comparison"]
    assert compared["rows"][0]["right"].startswith(f"{len(questions)} of ")
    assert max(first, len(json.dumps(compared, ensure_ascii=False, indent=2))) <= 8000
    return {"batches": len(batches), "calls": len(seen), "longest": max(seen), "compare": (first, seen[-1])}


def test_every_result_is_short_enough_for_a_model(connect: Connect, home: Path) -> None:
    extend(home, LONG_STAGE)
    with (home / "projects" / "toy_hooks.py").open("a", encoding="utf-8") as hooks:
        hooks.write(LONG)
    (home / "questions" / "toy.toml").unlink()
    questions = [f"question {number} {'chinese' if number % 3 else 'latin'} ".ljust(300, "x") for number in range(9)]
    seen = judge_long_ones(connect(home), home, [*questions, "question 9 huge"], "other")
    assert seen["batches"] > 10 and seen["longest"] > 20_000, seen
