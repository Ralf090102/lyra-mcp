"""A project's question set: how texts are compared, what is a mistake in the file, and how questions are added."""

from __future__ import annotations

import contextlib
import random
import sys
import tempfile
import threading
import tomllib
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from lyra.errors import LyraError
from lyra.questions import Question, QuestionError, add_questions, questions_path, read_questions

QUOTE = "a quote of some length"
CATS = Question("Do cats purr?", ("Cats purr when they are happy",), "Yes, é.")
CAPITAL = Question("What is the capital of Mongolia?", ())
FILE = """# Written by hand.
schema = 1

[[questions]]
query = "Do cats purr?"
expect = ["Cats purr when they are happy"]
reference = "Yes, é."

[[questions]]
query = "What is the capital of Mongolia?"
expect = []   # nothing in the data answers it
"""


@pytest.fixture
def path(tmp_path: Path) -> Path:
    path = questions_path(tmp_path, "toy")
    assert path == tmp_path / "questions" / "toy.toml"
    path.parent.mkdir()
    return path


# --- comparing -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("quote", "content", "right"),
    [
        ("information about muscle length", "Holds in forma-\ntion about **muscle** length, and more.", True),
        ("cafe\u0301 menu prices", "The CAFÉ menu\u00a0prices", True),
        ('the "best" cat\'s toy', "It is the “best” cat’s toy.", True),
        ("the ﬁrst straße 12", "THE FIRST STRASSE １２", True),
        ("Return rate is 80%", "Return rate is 18%", False),
        ("ang bayanihan ay 日本語", "Ang bayanihan ay: 日本語もある。", True),
        ("Cats purr when happy", "Cats purr when they are happy", False),
    ],
)
def test_a_quote_is_found_by_its_letters_and_digits_alone(quote: str, content: str, right: bool) -> None:
    assert Question("?", (quote,)).right(content) is right


def test_one_of_several_quotes_is_enough_and_none_makes_nothing_right() -> None:
    either = Question("How do pets sleep?", ("Cats sleep all day", "Dogs sleep at night"))
    assert either.answerable and either.right("Dogs sleep at night.") and not either.right("Fish sleep too.")
    assert not CAPITAL.answerable and not CAPITAL.right("Ulaanbaatar is the capital of Mongolia.")


def test_the_key_stands_for_all_three_texts_in_every_process() -> None:
    """Saved results hold it, so it may not change with a new version either. The digits are from `shasum -a 256`."""
    assert (CATS.key, Question("Do cats purr?", ()).key) == ("de2f16c03019", "a4827bbb9109")
    others = [
        Question("Do cats purr", CATS.expect, CATS.reference),
        Question(CATS.query, ("Cats purr when they are fed",), CATS.reference),
        Question(CATS.query, (*CATS.expect, "Cats purr when they are fed"), CATS.reference),
        Question(CATS.query, CATS.expect),
        Question(CATS.query, CATS.expect, ""),
    ]
    assert len({question.key for question in [CATS, *others]}) == 6


# --- facts ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fact", "answer"),
    [
        ("5", "It takes 5 % off."),
        ("5", "There are 5."),
        ("5", "(5)"),
        ("5", "between 1, 5 and 10"),
        ("110000", "It costs $110,000 a year."),
        ("110000", "Es kostet 110.000 Euro."),
        ("110,000", "110000 people"),
        ("110000", "110\u202f000 personnes"),
        ("1,110,000.5", "1110000,5 m"),
        ("1500", "1.500 seats"),
        ("1234.567", "1,234.567 g"),
        ("3.0", "version 3.0."),
        ("3.0", "um 3,0 Prozent"),
        ("49 euros", "It is 49 Euros."),
        ("49 euros", "**49**\neuros"),
        ("10 GB", "up to 10GB"),
        ("Jane O'Neil", "by Jane\nO\u2019Neil"),
        ("Jane Doe", "**Jane** Doe-Smith"),
        ("information", "the infor-\nmation desk"),
        ("Gr\u00f6\u00dfe", "die GRO\u0308SSE"),
        ("caf\u00e9", "Cafe\u0301s? No, the cafe\u0301."),
        ("max_tokens", "set `max_tokens` to 5"),
        ("2-3 days", "2\u20133 days"),
        ("2026-12-31", "on 2026/12/31"),
        ("49", "49\u5186\u3067\u3059"),
        ("\u7d5d", "\u7d5d\u3067\u3059"),
        ("\u6771\u4eac", "\u5834\u6240\u306f\u6771\u4eac\u99c5\u3067\u3059"),
        ("C", "C++ and C"),
        ("\u0930\u093e\u092e", "\u0936\u094d\u0930\u0940 \u0930\u093e\u092e, \u0939\u0948"),
        ("\u0915\u0940\u092e\u0924 40", "\u0915\u0940\u092e\u0924: 40 \u0930\u0941\u092a\u092f\u0947"),
    ],
)
def test_a_fact_that_an_answer_has(fact: str, answer: str) -> None:
    assert Question("?", (QUOTE,), facts=(fact,)).has_facts(answer)


@pytest.mark.parametrize(
    ("fact", "answer"),
    [
        ("5", "15"),
        ("5", "It is 5.5."),
        ("5", "0,5"),
        ("5", "the 5th"),
        ("5", "v5"),
        ("15", "1, 5 or 10 seats"),
        ("23 days", "2-3 days"),
        ("2-3 days", "23 days"),
        ("1015", "2026-10-15"),
        ("110000", "1,110,000"),
        ("110000", "110,0000"),
        ("110000", "110.00"),
        ("000", "110,000"),
        ("3.0", "30"),
        ("3.0", "3.01"),
        ("3.0", "13.0"),
        ("3.0", "v3.0"),
        ("3.0", "3"),
        ("490", "4.90"),
        ("12345", "1.2345"),
        ("4.90", "490"),
        ("4.9", "4.90"),
        ("Doe Jane", "Jane Doe"),
        ("Jane Doe", "Jane A. Doe"),
        ("month", "monthly"),
        ("cat", "concatenate"),
        ("Jane Doe", "Mary-Jane Does"),
        ("no", "None of them know."),
        ("yes", ""),
        (
            "\u0930\u093e\u092e",
            "\u0930\u093e\u092e\u093e\u092f\u0923 \u0939\u0948",
        ),  # R\u0101ma in R\u0101m\u0101ya\u1e47a: a vowel's sign follows
        ("\u092f\u0923", "\u0930\u093e\u092e\u093e\u092f\u0923"),
    ],
)
def test_a_fact_that_an_answer_only_seems_to_have(fact: str, answer: str) -> None:
    assert not Question("?", (QUOTE,), facts=(fact,)).has_facts(answer)


def test_an_answer_needs_all_of_the_facts() -> None:
    asked = Question("?", (QUOTE,), facts=("49", "month"))
    assert asked.has_facts("It is 49 euros a month.") and not asked.has_facts("It is 49 euros a year.")


def test_facts_dont_change_the_key() -> None:
    """Or adding some would detach every saved result."""
    assert replace(CATS, facts=("purr",)).key == CATS.key == "de2f16c03019"


@pytest.mark.parametrize("seed", range(20))
def test_a_fact_is_found_only_as_a_whole(seed: int) -> None:
    """In random text, apart by spaces or signs: always. With a letter, a digit, or a point and a digit stuck to it: never."""
    chance = random.Random(seed)
    letters = "abcxyzÄéß"

    def word() -> str:
        return "".join(chance.choice(letters) for _ in range(chance.randint(2, 8)))

    def number() -> str:
        return str(chance.randint(0, 99)) + chance.choice(["", ".5", ",25", ".0"])

    def some() -> str:
        return " ".join(word() for _ in range(chance.randint(0, 5)))

    for _ in range(200):
        fact = " ".join(chance.choice([word, number])() for _ in range(chance.randint(1, 3)))
        asked = Question("?", (QUOTE,), facts=(fact,))
        text = (
            some()
            + chance.choice([" ", "\n", " (", ' "', "**"])
            + fact
            + chance.choice([" ", "\n", ") ", '." ', "**"])
            + some()
        )
        assert asked.has_facts(text), (fact, text)
        stuck = [f"q{fact}", f"{fact}q", *([f"7{fact}", f"1.{fact}"] if fact[0].isdigit() else [])]
        stuck += [f"{fact}7", f"{fact}.7"] if fact[-1].isdigit() else []
        rest = f"{some()} . {some()}"
        for wrong in stuck:
            assert not asked.has_facts(f"{rest} {wrong} {rest}") or asked.has_facts(rest), (fact, wrong)


# --- reading -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("text", [FILE, "\ufeff" + FILE, FILE.replace("\n", "\r\n")])
def test_a_file_is_read(path: Path, text: str) -> None:
    path.write_bytes(text.encode("utf-8"))
    assert read_questions(path) == [CATS, CAPITAL]


def test_facts_are_read(path: Path) -> None:
    path.write_text(
        FILE.replace('reference = "Yes, é."', 'reference = "Yes, é."\nfacts = ["yes", "49"]'), encoding="utf-8"
    )
    assert read_questions(path) == [replace(CATS, facts=("yes", "49")), CAPITAL]
    path.write_text(FILE.replace('reference = "Yes, é."', 'reference = "Yes, é."\nfacts = []'), encoding="utf-8")
    assert read_questions(path) == [CATS, CAPITAL]


def test_mistakes_in_facts_are_all_told(path: Path) -> None:
    path.write_text(
        """schema = 1
[[questions]]
query = "Do cats purr?"
expect = ["Cats purr when they are happy"]
facts = ["", " -- ", "yes"]
[[questions]]
query = "What is the capital of Mongolia?"
expect = []
facts = ["Ulaanbaatar"]
[[questions]]
query = "What does it cost?"
expect = ["the premium plan is 49 euros a month"]
facts = [49]
[[questions]]
query = "What does the other one cost?"
expect = ["the smaller plan is 9 euros a month"]
facts = "9"
""",
        encoding="utf-8",
    )
    with pytest.raises(QuestionError) as caught:
        read_questions(path)
    assert caught.value.problems == [
        "toy.toml: question 1 (Do cats purr?): the fact '' has no letter or digit",
        "toy.toml: question 1 (Do cats purr?): the fact ' -- ' has no letter or digit",
        "toy.toml: question 2 (What is the capital of Mongolia?): `facts` are of an answer, and `expect` says that there is none",
        "toy.toml: question 3 (What does it cost?): `facts` must be a list of texts",
        "toy.toml: question 4 (What does the other one cost?): `facts` must be a list of texts",
    ]


def test_no_file_is_an_empty_set_and_a_folder_in_its_place_an_error(path: Path) -> None:
    assert read_questions(path) == []
    path.mkdir()
    with pytest.raises(QuestionError, match=r"toy\.toml: can't be read"):
        read_questions(path)


def test_every_mistake_is_reported_with_its_question(path: Path) -> None:
    path.write_text(
        """schema = 1
[[questions]]
query = "Do cats purr?"
expect = ["Cats purr when they are happy"]
[[questions]]
query = "Do dogs bark at every stranger who comes to the door?"
expects = ["Dogs bark at strangers"]
[[questions]]
query = "  "
expect = []
[[questions]]
query = "Do fish sleep?"
expect = ["They do: -- !!", "Fish sleep with open eyes"]
[[questions]]
query = "do CATS purr"
expect = []
[[questions]]
query = 7
expect = "Owls turn their heads"
reference = 1
""",
        encoding="utf-8",
    )
    with pytest.raises(QuestionError) as caught:
        read_questions(path)
    dogs = "toy.toml: question 2 (Do dogs bark at every stranger who comes…)"
    assert caught.value.problems == [
        f"{dogs}: `expects`: unknown key",
        f"{dogs}: `expect` is missing. Write `expect = []` if nothing in the data answers it",
        "toy.toml: question 3: `query` is blank",
        "toy.toml: question 4 (Do fish sleep?): the quote 'They do: -- !!' has fewer than 8 letters and digits, so it could be "
        "in any passage",
        "toy.toml: question 5 (do CATS purr): question 1 asks the same",
        "toy.toml: question 6: `query` must be text",
        "toy.toml: question 6: `expect` must be a list of texts",
        "toy.toml: question 6: `reference` must be text",
    ]
    assert str(caught.value) == "\n".join(caught.value.problems)


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("", "`schema` is missing"),
        ("schema = 2", "`schema` must be 1"),
        ("schema = true", "`schema` must be 1"),
        ("schema = 1\nquestion = 1", "`question`: unknown key"),
        ("schema = 1\n[questions]\nquery = 'Do cats purr?'", "[[questions]]"),
        ("schema = 1\nquestions = [1]", "question 1: must be a table"),
        ("schema = 1\n[[questions]", "isn't valid TOML"),
        ("schema = 1 # \udcff", "isn't valid TOML"),
    ],
)
def test_a_file_that_makes_no_sense(path: Path, text: str, words: str) -> None:
    path.write_bytes(text.encode("utf-8", "surrogateescape"))
    with pytest.raises(QuestionError) as caught:
        read_questions(path)
    assert caught.value.problems[0].startswith("toy.toml: ") and words in str(caught.value)


# --- adding --------------------------------------------------------------------------------------------------


def test_the_first_questions_make_the_file(tmp_path: Path) -> None:
    path = questions_path(tmp_path / "new home", "toy")
    assert add_questions(path, []) == 0 and not path.exists()
    assert add_questions(path, [CATS, CAPITAL]) == 2
    assert path.read_text(encoding="utf-8") == (
        'schema = 1\n\n[[questions]]\nquery = "Do cats purr?"\nexpect = ["Cats purr when they are happy"]\n'
        'reference = "Yes, é."\n\n[[questions]]\nquery = "What is the capital of Mongolia?"\nexpect = []\n'
    )


@pytest.mark.parametrize("start", ["", "\ufeff"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("end", ["", "\n", "  # the end"])
def test_adding_keeps_every_byte_that_was_there(path: Path, start: str, newline: str, end: str) -> None:
    before = (start + FILE.rstrip("\n").replace("\n", newline) + end.replace("\n", newline)).encode("utf-8")
    path.write_bytes(before)
    new = [Question("Do owls turn?", ("Owls turn their heads",)), Question("Do dogs bark?", (), "No\r\nidea.")]
    assert add_questions(path, new) == 4
    after = path.read_bytes()
    assert after.startswith(before)
    assert after.count(b"\n") == after.count(newline.encode()) and after.endswith(newline.encode())
    assert read_questions(path) == [CATS, CAPITAL, *new]
    assert [file.name for file in path.parent.iterdir()] == ["toy.toml"]


def test_any_text_survives(path: Path) -> None:
    pieces = ['"', "'", '"""', "'''", "\\", "\\u0041", "\n", "\r\n", "\t", "🐱\u200d👩", "[[questions]]", "#", "=", "é"]
    chance = random.Random(1)

    def text(number: int) -> str:
        return "".join(chance.choices(pieces, k=8)) + f" the text number {number}"

    new = [Question(text(n), (text(n), text(n + 1000)), text(n) if n % 2 else None) for n in range(200)]
    for start in range(0, 200, 50):
        assert add_questions(path, new[start : start + 50]) == start + 50
    assert read_questions(path) == new


@pytest.mark.parametrize(
    ("one", "other", "same"),
    [
        ("What is C++?", "What is C#?", False),
        ("Is 1.5 mg safe?", "Is 15 mg safe?", False),
        ("Is -5 degrees too cold?", "Is 5 degrees too cold?", False),
        ("What changed in 2.10?", "What changed in 21.0?", False),
        ("Do cats purr, or do dogs bark?", "  do CATS purr,\n or do dogs   bark", True),
        ("Who barks?", "who barks...", True),
        ("Who barks!", "Who barks\u2026", True),
        ("Who barks", "Who barks?!", True),
        ("Who barks? And why?", "who barks? and why", True),
        ("Who can receive A- blood?", "Who can receive A blood?", False),
        ("Is my blood A-?", "Is my blood A?", False),
        ("What is .NET?", "What is NET?", False),
        ("What does != do?", "What does = do?", False),
        ("What does the ! operator do?", "What does the operator do?", False),
        ("What does the ?? operator do?", "What does the ? operator do?", False),
        ("What is ..?", "What is .?", False),
        ("Do I need 2-3 eggs?", "Do I need 2 3 eggs?", False),
        ("Who can receive A\u2013 blood?", "Who can receive A blood?", False),
        ("What does ! mean?", "What does mean?", False),
        ("What is !", "What is", False),
        ("Is \u201c1.5\u201d mg safe?", "Is 1.5 mg safe?", False),
        ("Is a cat 5'11 long?", "Is a cat 5 11 long?", False),
        ("Do cats purr, or do dogs bark?", "Do cats purr or do dogs bark?", False),
        ("What is a well-known cat?", "What is a well known cat?", False),
    ],
)
def test_two_questions_are_the_same_apart_from_capitals_spaces_and_the_end(
    path: Path, one: str, other: str, same: bool
) -> None:
    """A repeat that is missed counts twice. Two questions taken for one make the whole set unreadable."""
    add_questions(path, [Question(one, ())])
    if same:
        with pytest.raises(QuestionError, match="question 1 asks the same"):
            add_questions(path, [Question(other, ())])
    else:
        assert add_questions(path, [Question(other, ())]) == 2 and len(read_questions(path)) == 2


@pytest.mark.skipif(sys.platform == "win32", reason="links need a privilege there, and files have no mode")
def test_a_linked_file_stays_linked_and_keeps_its_mode(path: Path, tmp_path: Path) -> None:
    own = tmp_path / "repo" / "questions.toml"
    own.parent.mkdir()
    own.write_text(FILE, encoding="utf-8")
    own.chmod(0o664)
    path.symlink_to(own)
    before = len(read_questions(path))
    assert add_questions(path, [Question("Is this new?", ())]) == before + 1
    assert path.is_symlink() and len(read_questions(own)) == before + 1
    assert own.stat().st_mode & 0o777 == 0o664 and list(own.parent.iterdir()) == [own]


def test_a_file_that_may_only_be_read_leaves_nothing_behind(path: Path) -> None:
    """Windows refuses to replace it."""
    path.write_text(FILE, encoding="utf-8")
    path.chmod(0o444)
    try:
        with contextlib.suppress(LyraError):
            add_questions(path, [Question("Is this new?", ())])
        assert [file.name for file in path.parent.iterdir()] == ["toy.toml"]
    finally:
        path.chmod(0o644)


def test_a_full_disk_leaves_nothing_behind(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path.write_text(FILE, encoding="utf-8")
    make = tempfile.NamedTemporaryFile

    def full(*args: Any, **more: Any) -> Any:
        file = make(*args, **more)
        monkeypatch.setattr(file, "write", lambda data: file.file.write(data[:5]) and _no_space())
        return file

    def _no_space() -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(tempfile, "NamedTemporaryFile", full)
    with pytest.raises(LyraError, match="No space left"):
        add_questions(path, [Question("Is this new?", ())])
    assert [file.name for file in path.parent.iterdir()] == ["toy.toml"] and path.read_text(encoding="utf-8") == FILE


@pytest.mark.parametrize(
    ("new", "words"),
    [
        ([Question("do cats PURR", ())], "new question 1 (do cats PURR): question 1 asks the same"),
        ([CAPITAL, Question("Fine?", ()), Question("fine", ())], "new question 1"),
        ([Question("Fine?", ()), Question("fine", ())], "new question 2 (fine): new question 1 asks the same"),
        ([Question("Fine?", ()), Question("Fish?", ("Fish",))], "new question 2 (Fish?): the quote 'Fish' has fewer"),
        ([Question("\n", ())], "new question 1: `query` is blank"),
        ([Question("a\x1b[31m", ())], "`query` holds the control character U+001B"),
        ([Question("Fish?", ("fish and more\x7f",))], "`expect` holds the control character U+007F"),
        ([Question("Fish?", (), "half \ud83d")], "`reference` holds half a surrogate pair, U+D83D"),
    ],
)
def test_wrong_questions_are_refused_and_the_file_stays(path: Path, new: list[Question], words: str) -> None:
    path.write_text(FILE, encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(QuestionError) as caught:
        add_questions(path, new)
    assert any(words in problem for problem in caught.value.problems), caught.value.problems
    str(caught.value).encode("utf-8")  # it can be shown
    assert path.read_bytes() == before and [file.name for file in path.parent.iterdir()] == ["toy.toml"]


@pytest.mark.parametrize("wrong", ["\n[[questions]]\nquery = 'Do owls turn?'\n", "\n[[questions"])
def test_a_file_with_a_mistake_is_not_extended(path: Path, wrong: str) -> None:
    path.write_text(FILE + wrong, encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(QuestionError):
        add_questions(path, [Question("Do dogs bark?", ())])
    assert path.read_bytes() == before


def test_a_form_that_cannot_be_extended_says_so(path: Path) -> None:
    """Valid TOML, to which no `[[questions]]` can be added."""
    path.write_text("schema = 1\nquestions = [{ query = 'Do cats purr?', expect = [] }]\n", encoding="utf-8")
    before = path.read_bytes()
    assert len(read_questions(path)) == 1
    with pytest.raises(QuestionError, match=r"nothing was added.*\[\[questions\]\]"):
        add_questions(path, [Question("Do dogs bark?", ())])
    assert path.read_bytes() == before


def test_a_file_that_cannot_be_written(tmp_path: Path) -> None:
    (tmp_path / "questions").write_text("in the way", encoding="utf-8")
    with pytest.raises(LyraError, match="can't be"):
        add_questions(questions_path(tmp_path, "toy"), [CATS])


def test_threads_that_add_at_once_all_get_theirs_in(path: Path) -> None:
    together = threading.Barrier(8)
    counts: list[int] = []

    def add(thread: int) -> None:
        together.wait()
        counts.extend(add_questions(path, [Question(f"Question {thread} {n}?", ())]) for n in range(5))

    threads = [threading.Thread(target=add, args=(thread,)) for thread in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(counts) == list(range(1, 41)) and len(read_questions(path)) == 40
    assert len(tomllib.loads(path.read_text(encoding="utf-8"))["questions"]) == 40


def test_questions_with_facts_are_added_and_one_that_is_there_isnt_changed(path: Path) -> None:
    with_facts = replace(CATS, facts=('49 "euros"', "Käse"))
    assert add_questions(path, [with_facts, CAPITAL]) == 2
    assert read_questions(path) == [with_facts, CAPITAL]
    before = path.read_bytes()
    with pytest.raises(QuestionError) as caught:
        add_questions(path, [replace(CATS, facts=("other",))])
    assert "question 1 asks the same" in str(caught.value) and "edit the file" in str(caught.value)
    assert path.read_bytes() == before
