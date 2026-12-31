"""What is on the page of a run, read from its HTML. The answers say how they are to be labelled, as in
`test_measure_answers`. That nothing runs or is loaded in a browser was tried by hand; here it is what the HTML allows.
"""

from __future__ import annotations

import base64
import hashlib
import re
from collections.abc import Iterator
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest

from lyra.judging import Addition, Label
from lyra.manifest import Variant, load_manifest
from lyra.measure import Comparison, show
from lyra.page import FOLDED_FROM
from lyra.questions import Question
from lyra.results import load, save
from tests.unit.test_measure_answers import Target, ask, by_user, by_words, compare, home, judge, newest

__all__ = ["home"]
EMPTY = {"meta", "br"}  # elements without an end


class Node:
    def __init__(self, tag: str, attributes: dict[str, str | None]) -> None:
        self.tag, self.attributes, self.inside = tag, attributes, list[Any]()

    def __iter__(self) -> Iterator[Node]:
        """All elements in it, in their order."""
        for one in self.inside:
            if isinstance(one, Node):
                yield one
                yield from one

    @property
    def text(self) -> str:
        return "".join(one if isinstance(one, str) else one.text for one in self.inside)

    def all(self, what: str) -> list[Node]:
        """By tag, or by `.class`."""
        return [
            one
            for one in self
            if one.tag == what or what in [f".{name}" for name in one.attributes.get("class", "").split()]
        ]

    def one(self, what: str) -> Node:
        (found,) = self.all(what)
        return found


class Reader(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.open = [Node("", {})]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = Node(tag, dict(attrs))
        self.open[-1].inside.append(node)
        if tag not in EMPTY:
            self.open.append(node)

    def handle_endtag(self, tag: str) -> None:
        assert self.open.pop().tag == tag, "an element ends inside another"

    def handle_data(self, data: str) -> None:
        self.open[-1].inside.append(data)


def read(done: Comparison) -> Node:
    assert done.run and done.run.page
    reader = Reader()
    reader.feed(Path(done.run.page).read_text(encoding="utf-8"))
    assert len(reader.open) == 1, "an element without its end"
    return reader.open[0]


def groups(page: Node) -> dict[str, list[str]]:
    """By heading, the questions under it."""
    return {one.one("h3").text: [card.one("h4").text for card in one.all("article")] for one in page.all(".group")}


def card(page: Node, question: str) -> Node:
    (found,) = [one for one in page.all("article") if one.one("h4").text == question]
    return found


def judged(home: Path, target: Target, questions: list[Question], *styles: str, **more: Any) -> Comparison:
    compare(home, target, questions, *styles, **more)
    judge(home)
    return compare(home, target, questions, *styles, **more)


PLAIN = {"a1": "yes", "a2": "yes", "a3": "no", "a4": "yes big", "a5": "yes", "n1": "none", "n2": "none big"}
OTHER = {"a1": "no", "a2": "yes", "a3": "yes", "a4": "yes little", "a5": "no", "n1": "none", "n2": "none big"}


# --- what decided ---------------------------------------------------------------------------------------------------


def test_the_questions_that_decided_are_there_won_and_lost_apart(home: Path) -> None:
    """a3 is right now, a4 has nothing made up any more, a1 and a5 are no longer right."""
    page = read(judged(home, Target(PLAIN, other=OTHER), ask(5, 2), "other"))
    assert groups(page) == {"Won: 2 questions": ["a3", "a4"], "Lost: 2 questions": ["a1", "a5"]}
    assert [one.text for one in card(page, "a3").all(".changed")] == ["right under other only"]
    assert [one.text for one in card(page, "a4").all(".changed")] == ["made up under baseline only"]
    assert [one.text for one in card(page, "a1").all(".changed")] == ["right under baseline only"]


def test_a_question_that_is_right_now_and_made_up_too_is_neither_won_nor_lost(home: Path) -> None:
    page = read(judged(home, Target({"a1": "no"}, other={"a1": "yes big"}), ask(1, 0), "other"))
    assert groups(page) == {"Won and lost at once: 1 question": ["a1"]}
    changed = [one.text for one in card(page, "a1").all(".changed")]
    assert changed == ["right under other only", "made up under other only"]


def test_both_answers_stand_side_by_side_with_their_labels(home: Path) -> None:
    done = judged(home, Target({"a1": "yes big and little"}, other={"a1": "no"}), ask(1, 0), "other")
    left, right = card(read(done), "a1").all(".side")
    assert left.one("h5").text == "baseline" and right.one("h5").text == "other"
    assert left.one(".answer").text == "a1: yes big and little" and right.one(".answer").text == "a1: no"
    assert [(one.attributes["class"], one.text) for one in left.all("mark")] == [
        ("serious", "big"),
        ("small", "little"),
    ]
    assert right.all("mark") == []
    ids = {item.row: item.id for batch in newest(home).batches for item in batch}
    said = [" ".join(one.one(".label").text.split()) for one in (left, right)]
    assert said == [
        f"right: \u201cyes\u201d made up: \u201cbig\u201d small additions: \u201clittle\u201d {ids['baseline']}, by the judge",
        f"wrong {ids['other']}, by the judge",
    ]


def test_serious_words_within_small_ones_are_marked_as_serious(home: Path) -> None:
    target = Target({"a1": "yes it is"}, other={"a1": "no"})
    compare(home, target, ask(1, 0), "other")
    more = [Addition(words="it", serious=True), Addition(words="yes it is", serious=False)]
    judge(
        home, lambda id, answer: by_words(id, answer).model_copy(update={"additions": more if "yes" in answer else []})
    )
    page = read(compare(home, target, ask(1, 0), "other"))
    marks = [(one.attributes["class"], one.text) for one in card(page, "a1").all("mark")]
    assert marks == [("small", "yes "), ("serious", "it"), ("small", " is")]


def test_what_was_expected_and_given_is_folded_under_them(home: Path) -> None:
    """`k` changes what the model is given; `other` gives it the same as the baseline."""

    class Several(Target):
        def functions(self) -> dict[str, Any]:
            def retrieve(query_text: str, k: int = 3) -> Any:
                return [{"id": str(n), "content": f"text {n} on {query_text}", "score": 1} for n in range(k)]

            return super().functions() | {"retrieve": retrieve}

    target = Several({"a1": "no"}, other={"a1": "yes"})
    more = {"variants": {"less": Variant(args={"retrieve": {"k": 1}, "generate": {"style": "other"}})}}
    page = read(judged(home, target, ask(1, 0), "other", **more))
    less, same = [one.one("details") for one in page.all("article")]
    assert "open" not in same.attributes
    assert [one.text for one in same.one(".expected").all(".words")] == ["text on a1"]
    assert "the same for both" in same.text and len(same.all(".given")) == 1
    before, now = [[one.text for one in given.all(".words")] for given in less.all(".given")]
    assert before == [f"text {n} on a1" for n in range(3)] and now == before[:1]
    assert "the same for both" not in less.text


def test_a_question_without_an_answer_says_so(home: Path) -> None:
    page = read(judged(home, Target({"n1": "none"}, other={"n1": "none big"}), ask(1, 1), "other"))
    assert "The documents don\u2019t answer this." in card(page, "n1").text


def test_each_variant_has_its_own_section(home: Path) -> None:
    target = Target({"a1": "yes"}, other={"a1": "no"}, third={"a1": "yes"})
    page = read(judged(home, target, ask(2, 0), "other", "third"))
    other, third = page.all(".variant")
    assert other.one("h2").text == "other against baseline" and third.one("h2").text == "third against baseline"
    assert [one.one("h4").text for one in other.all("article")] == ["a1"] and third.all("article") == []
    assert "No question was won or lost" in third.text


def test_the_top_leads_to_each_group(home: Path) -> None:
    target = Target(PLAIN, other=OTHER, third=PLAIN | {"a3": "yes"})
    page = read(judged(home, target, ask(5, 2), "other", "third"))
    entries = [" ".join(one.text.split()) for one in page.one("nav").all("li")]
    assert entries == [
        "other against baseline: Won: 2 questions, Lost: 2 questions",
        "third against baseline: Won: 1 question",
    ]
    places = {one.attributes["id"]: one.one("h3").text for one in page.all(".group")}
    links = {one.attributes["href"]: one.text for one in page.one("nav").all("a")}
    assert links == {f"#{place}": heading for place, heading in places.items()} and len(links) == 3


def test_with_several_answers_all_of_them_are_there(home: Path) -> None:
    target = Target({"a1": ["yes", "no", "yes"]}, other={"a1": ["yes", "yes big", "yes"]})
    page = read(judged(home, target, ask(1, 0), "other", runs=3))
    found = card(page, "a1")
    assert [one.text for one in found.all(".changed")] == [
        "right: 2 of 3 under baseline, 3 of 3 under other",
        "made up: 0 of 3 under baseline, 1 of 3 under other",
    ]
    assert [one.text for one in found.all(".answer")] == [
        f"a1: {one}" for one in ("yes", "no", "yes", "yes", "yes big", "yes")
    ]


def test_an_empty_answer_is_there_without_an_id(home: Path) -> None:
    class Silent(Target):
        def generate(self, query: str, documents: Any = None, style: str = "plain") -> str:
            return "" if style == "other" else super().generate(query, documents, style)

    left, right = card(read(judged(home, Silent({"a1": "yes"}, other={}), ask(1, 0), "other")), "a1").all(".side")
    assert "The answer is empty, which counts as wrong." in right.text and "by the judge" not in right.text


# --- the rest -------------------------------------------------------------------------------------------------------


def test_the_top_has_the_table_and_the_notes(home: Path) -> None:
    done = judged(home, Target(PLAIN, other=OTHER), ask(5, 2), "other")
    page = read(done)
    table = [[" ".join(cell.text.split()) for cell in row.inside] for row in page.one("table").all("tr")]
    by_name = {row.one(".name").text: cells[1:] for row, cells in zip(page.all("tr")[1:], table[1:], strict=True)}
    assert table[0][1:] == ["baseline", "other"]
    assert by_name["right"] == ["4 of 5 38-96%", "3 of 5 23-88% can't tell: 1 won, 2 lost, p = 1"]
    assert by_name["made up"][0].startswith("2 of 7") and by_name["made up"][1].startswith("1 of 7")
    assert by_name["small"] == ["0", "1"] and by_name["not there"] == ["2 of 2", "2 of 2"]
    assert by_name["found"][0].startswith("5 of 5")
    notes = [one.text for one in page.one(".notes").all("li")]
    assert notes == [*done.rows[1].notes, *done.notes]
    assert "It holds texts of the project\u2019s documents" in page.text and "isn\u2019t made up" in page.text


def test_other_made_up_answers_are_folded_by_row(home: Path) -> None:
    """n2 is made up in both rows, so it decided nothing. a4 did, so it isn't there again."""
    page = read(judged(home, Target(PLAIN, other=OTHER), ask(5, 2), "other"))
    rest = page.one(".rest")
    assert [one.text for one in rest.all("h3")] == ["baseline", "other"]
    assert rest.tag == "details" and "open" not in rest.attributes
    assert [one.text for one in rest.all("h4")] == ["n2", "n2"]
    assert [one.text for one in rest.all("mark")] == ["big", "big"]


def test_answers_that_the_judge_labelled_in_two_ways_are_there(home: Path) -> None:
    target = Target({f"a{n}": "yes" for n in range(1, 11)})
    compare(home, target, ask(10, 0))
    (again,) = [item for batch in newest(home).batches for item in batch if item.again]
    judge(home, lambda id, answer: Label(id=id, does="wrong") if id == again.id else by_words(id, answer))
    page = read(compare(home, target, ask(10, 0)))
    (one,) = page.one(".unsteady").all("article")
    labels = [" ".join(label.text.split()) for label in one.all(".label")]
    assert labels == [f"right: \u201cyes\u201d {again.again}, by the judge", "The second time: wrong"]
    line = newest(home).run.lines[again.row, again.question, again.number]
    by_user(home, line.answer or "", "not_there", "yes")
    (one,) = read(compare(home, target, ask(10, 0))).one(".unsteady").all("article")
    assert [" ".join(label.text.split()) for label in one.all(".label")] == labels


def test_with_nothing_decided_it_says_so_and_shows_the_rest(home: Path) -> None:
    page = read(judged(home, Target({"a1": "yes big"}, other={"a1": "yes big"}), ask(2, 0), "other"))
    assert groups(page) == {} and "No question was won or lost" in page.text
    assert [one.text for one in page.one(".rest").all("h4")] == ["a1", "a1"]


def test_a_comparison_without_variants_has_no_sides(home: Path) -> None:
    page = read(judged(home, Target({"a1": "yes big"}), ask(2, 0)))
    assert page.all(".variant") == [] and "There is only one setting" in page.text
    assert [one.text for one in page.one(".rest").all("h4")] == ["a1"]


def test_a_variant_that_failed_at_once_says_why(home: Path) -> None:
    target = Target({"a1": "yes"}, other={"a1": "yes"})
    target.broken.add(("other", "a1", 0))
    page = read(judged(home, target, ask(2, 0), "other"))
    (variant,) = page.all(".variant")
    assert "CUDA out of memory" in variant.text and variant.all("article") == []
    (error,) = page.one(".errors").all("li")
    assert error.text.startswith("other: 1 question failed: ") and "CUDA out of memory" in error.text


def test_against_a_saved_result(home: Path) -> None:
    save(home, "toy", "old", judged(home, Target({"a1": "no", "a2": "yes"}), ask(2, 0)))
    before = load(home, "toy", "old")
    page = read(judged(home, Target({"a1": "yes", "a2": "yes"}), ask(2, 0), before=before))
    assert groups(page) == {"Won: 1 question": ["a1"]} and "before is the saved result old" in page.text


# --- when it is written ---------------------------------------------------------------------------------------------


def test_the_page_comes_with_the_last_label(home: Path) -> None:
    target = Target({"a1": "yes"})
    first = compare(home, target, ask(2, 0))
    assert first.run and first.run.page is None and not (Path(first.run.folder) / "page.html").exists()
    judge(home)
    done = compare(home, target, ask(2, 0))
    assert done.run and done.run.page == str(Path(done.run.folder) / "page.html") and Path(done.run.page).exists()


def test_there_is_no_page_of_answers_that_nobody_can_judge(home: Path) -> None:
    done = compare(home, Target({}), ask(2, 0), pipeline="own")
    assert done.run and done.run.of == 2 and done.run.page is None


def test_a_label_of_the_users_changes_the_page(home: Path) -> None:
    target = Target({"a1": "yes"}, other={"a1": "no"})
    judged(home, target, ask(1, 0), "other")
    by_user(home, "a1: no", "right", "no")
    judging = newest(home)
    page = read(show(judging.run, judging, load_manifest(home / "projects" / "toy.toml"), ask(1, 0)))
    assert groups(page) == {} and "No question was won or lost" in page.text
    by_user(home, "a1: no", "right", "no", Addition(words="a1", serious=True))
    judging = newest(home)
    page = read(show(judging.run, judging, load_manifest(home / "projects" / "toy.toml"), ask(1, 0)))
    assert "by you" in card(page, "a1").all(".label")[1].text


def test_an_old_page_goes_when_answers_wait_again(home: Path) -> None:
    target = Target({"a1": "yes", "a2": "yes"})
    target.broken.add(("plain", "a2", 1))
    compare(home, target, ask(2, 0))
    judging = judge(home)
    old = show(judging.run, judging, load_manifest(home / "projects" / "toy.toml"), ask(2, 0))
    assert old.run and old.run.page and Path(old.run.page).exists()
    done = compare(home, target, ask(2, 0))  # a2 works now, so its answer waits
    assert done.run and done.run.page is None and not Path(old.run.page).exists()


def test_a_page_that_cant_be_written_is_a_note(home: Path) -> None:
    target = Target({"a1": "yes"})
    compare(home, target, ask(1, 0))
    (judge(home).run.folder / "page.html").mkdir()
    done = compare(home, target, ask(1, 0))
    assert done.run and done.run.page is None and any("the page can't be written" in note for note in done.run.notes)


# --- texts of others ------------------------------------------------------------------------------------------------

HOSTILE = [
    "<script>document.title='ran'</script>",
    "<img src=x onerror=\"document.title='ran'\">",
    "</details></div></article><h1>out</h1>",
    "[link](javascript:document.title='ran') <a href=\"javascript:document.title='ran'\">a</a>",
    "</style><style>*{display:none}</style>",
    "\u202egnihton\u202c null \x00 &lt;b&gt; &#60; \u2028 <!-- ]]> -->",
    "<iframe src='https://example.com'></iframe><link rel=stylesheet href='https://example.com/a.css'>",
]


def test_texts_of_others_stay_texts(home: Path) -> None:
    text = " ".join(HOSTILE)

    class Hostile(Target):
        def generate(self, query: str, documents: Any = None, style: str = "plain") -> str:
            return ("yes " if style == "other" else "no ") + text

        def functions(self) -> dict[str, Any]:
            return super().functions() | {
                "retrieve": lambda query_text, k=3: [{"id": "d", "content": text, "score": 1}]
            }

    questions = [Question(f"{text} {n}?", (text,)) for n in range(2)]
    target = Hostile({}, other={})
    compare(home, target, questions, "other")

    def label(id: str, answer: str) -> Label:
        return Label(
            id=id,
            does="right" if answer.startswith("yes") else "wrong",
            words=HOSTILE[0],
            additions=[Addition(words=one, serious=place % 2 == 0) for place, one in enumerate(HOSTILE[:5])],
        )

    judge(home, label)
    page = read(compare(home, target, questions, "other"))
    tags = "html head meta title style body main header nav section article details summary div p h1 h2 h3 h4 h5 ul li"
    tags += " table thead tbody tr th td span strong code bdi mark a"
    assert {one.tag for one in page} <= set(tags.split())
    attributes = "class id href lang charset name content http-equiv scope dir tabindex role aria-label"
    assert {name for one in page for name in one.attributes} <= set(attributes.split())
    assert {one.attributes["href"] for one in page.all("a")} == {"#1-won"}
    assert len(page.all("style")) == 1
    shown = text.replace("\x00", "\ufffd")
    assert [one.text for one in page.all(".answer")] == [f"{first} {shown}" for first in ("no", "yes") * 2]
    behind = [one for kind in (".expected", ".given") for part in page.all(kind) for one in part.all(".words")]
    assert len(behind) == 4 and all(one.text == shown for one in behind)
    assert page.all("h4")[0].text == f"{shown} 0?"


def test_nothing_but_its_own_styles_is_allowed(home: Path) -> None:
    page = read(judged(home, Target({"a1": "yes"}), ask(1, 0)))
    (policy,) = [one for one in page.all("meta") if one.attributes.get("http-equiv") == "Content-Security-Policy"]
    digest = base64.b64encode(hashlib.sha256(page.one("style").text.encode()).digest()).decode()
    assert policy.attributes["content"] == (
        f"default-src 'none'; style-src 'sha256-{digest}'; base-uri 'none'; form-action 'none'"
    )
    assert not re.search(r"url\(|@import", page.one("style").text)


@pytest.mark.parametrize(("length", "folded"), [(FOLDED_FROM, False), (FOLDED_FROM + 1, True)])
def test_long_texts_fold_and_nothing_of_them_is_lost(home: Path, length: int, folded: bool) -> None:
    class Long(Target):
        def generate(self, query: str, documents: Any = None, style: str = "plain") -> str:
            answer = super().generate(query, documents, style) + " "
            return answer + "word " * ((length - len(answer)) // 5) + "x" * ((length - len(answer)) % 5)

    target = Long({"a1": "yes"}, other={"a1": "no"})
    compare(home, target, ask(1, 0), "other")

    def label(id: str, answer: str) -> Label:  # one addition, over the place where it is cut
        return Label(
            id=id,
            does="wrong" if "no" in answer else "right",
            words="yes",
            additions=[Addition(words=" ".join(["word"] * (length // 5 - 10)), serious=True)],
        )

    judge(home, label)
    answers = card(read(compare(home, target, ask(1, 0), "other")), "a1").all(".answer")
    assert [bool(one.all("details")) for one in answers] == [folded, folded]
    for one in answers:
        whole = "".join(part.text for part in one.all(".words")) if folded else one.text
        assert len(whole) == length and whole.count("word") >= length // 5 - 5
        if folded:
            assert "open" not in one.one("details").attributes and "marked" in one.one("summary").text
