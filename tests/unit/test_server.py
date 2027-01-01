"""How the MCP results cut text. What needs a client is in tests/integration/test_stdio.py."""

from __future__ import annotations

import copy
from dataclasses import replace
from pathlib import Path
from typing import Any

import pydantic_core
import pytest

from lyra.engine import PipelineRun, StageRun
from lyra.errors import StageFailed
from lyra.manifest import Variant
from lyra.mcp_models import Compared, DocumentText, PipelineResult, StageResult
from lyra.measure import Answers, Comparison, Difference, KeptRun, Mean, Share
from lyra.models import Document, StageOutput
from lyra.questions import Question
from tests.unit import test_measure


def shown(max_chars: int, content: str = "abc", **metadata: Any) -> dict[str, Any]:
    document = Document(id="1", content=content, score=0.5, metadata=metadata)
    before = document.model_copy(deep=True)
    result = DocumentText.of(document, max_chars).model_dump()
    assert document == before
    return {name: value for name, value in result.items() if name not in ("id", "score")}


@pytest.mark.parametrize(
    ("max_chars", "content", "expected"),
    [
        (3, "abc", {"content": "abc"}),
        (3, "abcd", {"content": "abc", "truncated": True, "length": 4}),
        (0, "abcdefgh", {"content": "abcdefgh"}),
        (2, "日本語", {"content": "日本", "truncated": True, "length": 3}),
        (3, "", {"content": ""}),
    ],
)
def test_a_document_is_cut_to_so_many_characters(max_chars: int, content: str, expected: dict[str, Any]) -> None:
    assert shown(max_chars, content) == expected


def test_a_long_metadata_value_marks_the_document() -> None:
    """Fed back, the document would lose the rest of the value."""
    assert shown(4, page="12345", source="a.md") == {
        "content": "abc",
        "metadata": {"page": "1234", "source": "a.md"},
        "truncated": True,
        "length": 3,
        "metadata_lengths": {"page": 5},
    }


def test_the_arguments_of_a_run_are_shown_and_long_text_in_them_is_cut() -> None:
    args = {"k": 5, "prompt": "é" * 10_000, "filter": {"lang": ["x" * 201, "y" * 200]}}
    before = copy.deepcopy(args)
    run = StageRun("r1", "p", "generate", StageOutput(answer="a", seconds=1, cold=False), args, [], "d")
    shown = StageResult.of(run, 500).model_dump()
    assert shown["args"] == {"k": 5, "prompt": "é" * 200 + "…", "filter": {"lang": ["x" * 200 + "…", "y" * 200]}}
    assert args == before


def test_metadata_that_is_not_text() -> None:
    """A cut number would be another number. A nested value is as long as its JSON text, whatever it holds."""
    plain = {"year": 2026, "ratio": 0.123456, "draft": False, "parent": None}
    assert shown(3, **plain) == {"content": "abc", "metadata": plain}
    small: dict[str, Any] = {"tags": ["a", "b"], "where": {"page": 1}}
    assert shown(20, **small) == {"content": "abc", "metadata": small}
    vector = shown(20, vector=[0.25] * 1000, where={"書": "本" * 30})
    assert vector["metadata"] == {"vector": "[0.25, 0.25, 0.25, 0", "where": '{"書": "本本本本本本本本本本本本本'}
    assert vector["metadata_lengths"] == {"vector": 6000, "where": 39} and vector["truncated"] is True
    assert shown(0, vector=[0.25] * 1000)["metadata"] == {"vector": [0.25] * 1000}


@pytest.mark.parametrize(
    ("max_chars", "answer", "expected"),
    [
        (5, "short", {"answer": "short"}),
        (5, "longer", {"answer": "longe", "truncated": True, "length": 6}),
        (0, "longer", {"answer": "longer"}),
        (5, "", {"answer": ""}),
    ],
)
def test_an_answer_is_cut_like_a_document(max_chars: int, answer: str, expected: dict[str, Any]) -> None:
    output = StageOutput(answer=answer, seconds=1.23456, cold=False)
    run = StageRun("r1", "p", "generate", output, {}, [], "d")
    told = {"run_id": "r1", "stage": "generate", "seconds": 1.235, "cold": False}
    assert StageResult.of(run, max_chars).model_dump() == told | expected


def test_what_the_model_was_given_is_cut_like_a_document() -> None:
    def shown(given: list[str] | None, max_chars: int = 5) -> dict[str, Any]:
        output = StageOutput(answer="a", given=given, seconds=1, cold=False)
        run = StageRun("r1", "p", "generate", output, {}, [], "d", given=["the content of a document"])
        steps = [run, StageRun("r2", "p", "judge", StageOutput(scores={"n": 1}, seconds=1, cold=False), {}, [], "d")]
        last = StageResult.of(run, max_chars).model_dump()
        earlier = PipelineResult.of(PipelineRun("p", "q", "ok", steps), max_chars).model_dump()["earlier_steps"][0]
        both = [{key: value for key, value in one.items() if "given" in key} for one in (last, earlier)]
        assert both[0] == both[1]
        return both[0]

    assert shown(["short", "longer"]) == {"given": ["short", "longe"], "given_lengths": [5, 6]}
    assert shown(["short", ""]) == {"given": ["short", ""]} and shown([]) == {"given": []}
    assert shown(["longer"], 0) == {"given": ["longer"]}
    assert shown(None) == {}  # these are the documents of the step before, which are there already


def hundred(home: Path, changes: dict[str, range], fails: range = range(0)) -> Comparison:
    """100 questions of 300 characters, 20 of them without an answer. A variant changes those in its range: there it
    finds what the baseline misses, and misses what the baseline finds."""
    names = [f"question {number} ".ljust(300, "x") for number in range(100)]
    questions = [Question(name, ("the passage",) if number < 80 else ()) for number, name in enumerate(names)]

    def retrieve(query_text: str, k: int = 2, mode: str = "") -> Any:
        number = int(query_text.split()[1])
        if number in fails and mode:
            raise StageFailed("call", "RuntimeError", "no such model\n" + "a long line of a traceback\n" * 200)
        found = (number % 2 == 0) != (number in changes.get(mode, ()))
        return [{"id": "1", "content": "the passage" if found else "another one", "score": 0.9}] if found or k else []

    variants = {name: Variant(args={"retrieve": {"mode": name}}) for name in changes}
    return test_measure.compare(home, variants, questions, functions={"retrieve": retrieve})


def as_sent(result: Compared) -> str:
    return pydantic_core.to_json(result.model_dump(), indent=2).decode()


def test_a_large_comparison_fits_into_8000_characters(tmp_path: Path) -> None:
    home = test_measure.make_home(tmp_path)
    names = ["wide", "strict", "cosine", "no-reranker"]
    done = hundred(home, {name: range(5 * place, 5 * place + 40) for place, name in enumerate(names)})
    result = Compared.of(done)
    assert 6000 < len(as_sent(result)) <= 8000
    for row, whole in zip(result.rows[1:], done.rows[1:], strict=True):
        lost = [query for queries in row.lost.values() for query in queries]
        assert (len(whole.won), len(whole.lost)) == (20, 20)
        assert (row.more["won"], row.more["lost"]) == (20 - len(row.won), 20 - len(lost))
        assert len(row.won) == len(lost) == len(result.rows[1].won) >= 1  # each list is as long as the others
        assert all(query.startswith("question ") and len(query) == 101 and query[-1] == "\u2026" for query in lost)
        assert row.verdicts["found"].startswith("can't tell: 20 won, 20 lost")


def test_lists_hold_ten_questions_where_there_is_room(tmp_path: Path) -> None:
    [_, wide] = Compared.of(hundred(test_measure.make_home(tmp_path), {"wide": range(24)})).rows
    assert len(wide.won) == sum(map(len, wide.lost.values())) == 10 and wide.more == {"won": 2, "lost": 2}
    [alone] = Compared.of(hundred(test_measure.make_home(tmp_path / "b"), {})).rows
    missed = [f"question {number} ".ljust(100, "x") + "\u2026" for number in range(1, 20, 2)]
    assert alone.missed == {"retrieve never found it": missed}
    assert alone.more == {"missed": 50}  # 40 with an answer, and 20 for which it finds something anyway


def test_a_long_error_does_not_push_out_the_rest(tmp_path: Path) -> None:
    names = ["wide", "strict", "cosine", "no-reranker"]
    done = hundred(test_measure.make_home(tmp_path), {name: range(40) for name in names}, fails=range(90, 100))
    result = Compared.of(done)
    assert len(as_sent(result)) <= 8000
    chatty = Compared.of(replace(done, notes=[f"warning {number}: " + "y" * 1000 for number in range(20)]))
    assert len(as_sent(chatty)) <= 8000 and all(note.startswith("warning ") for note in chatty.notes)
    for row in result.rows[1:] + chatty.rows[1:]:
        assert row.failed == 10 and row.error and "RuntimeError during call: no such model" in row.error
        assert row.won and row.lost


def test_a_row_with_another_pipeline_scores_of_some_and_one_unfinished(tmp_path: Path) -> None:
    done = hundred(test_measure.make_home(tmp_path), {"wide": range(4), "slow": range(4)})
    baseline, wide, _ = done.rows
    wide = replace(wide, pipeline="full", scores={"overlap": Mean(0.4381234, 7), "length": Mean(1234.56, 100)})
    result = Compared.of(replace(done, rows=[baseline, wide], unfinished=["slow"]))
    assert result.model_dump()["unfinished"] == {"rows": ["slow"]}  # nothing is kept, so there is no more to say
    first, second = (row.model_dump() for row in result.rows)
    assert "pipeline" not in first and "scores" not in first and "missed" not in first
    assert second["pipeline"] == "full" and second["scores"] == {"overlap": 0.4381, "length": 1235}
    assert second["scored"] == {"overlap": 7}


def test_what_a_comparison_says_of_the_answers(tmp_path: Path) -> None:
    done = hundred(
        test_measure.make_home(tmp_path), {name: range(40) for name in ("wide", "strict", "cosine", "exact")}
    )
    waiting = [*range(1, 4), *range(5, 340, 2), 341, 342]
    run = KeptRun("r", "a folder", ["went on"], 1, 500, 500, 1.23456, 100, 612, waiting, 0)
    result = Compared.of(replace(done, run=run), notes=["first"]).model_dump()
    assert result["answers"].pop("next").startswith("Judge them now, without asking.")
    assert result["answers"].pop("batches").startswith("1-3, 5, 7, 9, ")
    assert result["answers"] == {"waiting": 512} and result["notes"][:2] == ["first", "went on"]
    assert "page" not in result and "unfinished" not in result

    share, mean = Share(31, 40, 0.62, 0.894), Mean(0.775, 40)
    both = [Answers(100, facts=share, right=one, made_up=one, small=0, not_there=share) for one in (share, mean)]
    against = {name: Difference(-0.1, 40, 1, 9, 0.02, "worse") for name in ("right", "made_up")}
    rows = [replace(row, answers=both[0], against={**row.against, **against}) for row in done.rows]
    judged = replace(run, judged=612, waiting=[], page="page.html")
    whole = Compared.of(replace(done, run=judged, rows=[*rows[:-1], replace(rows[-1], answers=both[1])]))
    assert len(as_sent(whole)) <= 8000 and whole.page == "page.html" and "answers" not in whole.model_dump()
    seen = whole.model_dump()["rows"]
    said = "31 of 40 (62-89%)"
    assert {name: seen[0][name] for name in ("facts", "right", "made_up", "small", "not_there")} == {
        "facts": said,
        "right": said,
        "made_up": said,
        "small": 0,  # which says that none of them has a small addition
        "not_there": said,
    }
    assert (seen[-1]["right"], seen[-1]["made_up"]) == ("78% of 40", "78% of 40")  # several answers to a question
    assert seen[1]["verdicts"]["right"] == seen[1]["verdicts"]["made_up"] == "worse: 1 won, 9 lost, p = 0.02"


def test_a_comparison_without_a_finished_row(tmp_path: Path) -> None:
    done = hundred(test_measure.make_home(tmp_path), {"wide": range(4)})
    run = KeptRun("r", "a folder", [], 1, 30, 200, 1.23456, 0, 0, [], 0)
    result = Compared.of(replace(done, rows=[], unfinished=["baseline", "wide"], run=run, notes=["n"])).model_dump()
    assert result == {
        "project": "toy",
        "pipeline": "query",
        "questions": 100,
        "without_an_answer": 20,
        "unfinished": {"rows": ["baseline", "wide"], "asked": 30, "of": 200, "seconds_each": 1.235},
        "notes": ["n"],
    }


def test_a_score_of_which_lower_is_better_is_marked(tmp_path: Path) -> None:
    done = hundred(test_measure.make_home(tmp_path), {"wide": range(4)})
    baseline, wide = done.rows
    wide = replace(
        wide,
        scores={"errors": Mean(0.1, 100), "exact": Mean(0.5, 100)},
        against={"scores.errors": Difference(-0.3, 100, 90, 0, 0.001, "better")},
    )
    result = Compared.of(replace(done, rows=[baseline, wide], lower_is_better=["errors"]))
    row = result.rows[1].model_dump()
    assert row["scores"] == {"errors (lower is better)": 0.1, "exact": 0.5}
    assert row["verdicts"] == {"errors (lower is better)": "better: -0.3, p = 0.001"}
