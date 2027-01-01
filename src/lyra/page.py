"""The page of a run: the answers that decided a verdict, side by side, with the words that a judge took exception to.

One file that runs nothing and loads nothing. The texts in it come from the target, the questions and the judge, so each
goes through `_text`, which leaves no markup in it, and none is ever put into an attribute.
"""

from __future__ import annotations

import base64
import hashlib
import re
from collections.abc import Iterator, Sequence
from html import escape
from itertools import groupby
from pathlib import Path

from lyra.answers import Line, Run
from lyra.errors import LyraError
from lyra.judging import Judging, Label, Labelled, find_words
from lyra.lock import replace_file
from lyra.measure import MADE_UP, RIGHT, Comparison, Row
from lyra.questions import Question
from lyra.report import columns, counts, errors, notes, p_value, title

FOLDED_FROM = 3000  # characters of a text
BEFORE_FOLD = 1500  # of those, how many are seen at once
FORBIDDEN = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]")  # in HTML: control characters, halves of a pair
SMALL, SERIOUS = 1, 2  # how a sign of an answer is marked
IDS = {"Won": "won", "Lost": "lost", "Won and lost at once": "lost-and-won"}  # of the groups of questions
HINTS = {
    "found": "a right document came out of the last step for documents",
    "silent": "no document came out, and there is no answer",
    "rank": "1 is best: 1 / place of the first right document, on average",
    "characters": "in the documents of a question, on average",
    "facts": "the answer has the words that the question names",
    "right": "of the questions with an answer",
    "made up": "something serious that the model wasn\u2019t given",
    "small": "answers that add small things only",
    "not there": "of the questions without an answer: the model says so",
    "seconds": "for a question, the median",
}
STYLE = """
:root { color-scheme: light dark; --page: #fff; --back: #f4f5f6; --text: #1b1e22; --soft: #59616a; --line: #d5d9de;
  --serious: #ffd8d1; --serious-line: #b3261e; --small: #fcefc2; --small-line: #7d6100; --good: #146238; }
@media (prefers-color-scheme: dark) { :root { --page: #16181b; --back: #212428; --text: #e6e8ea; --soft: #a5adb5;
  --line: #3b4148; --serious: #64211a; --serious-line: #ff9f91; --small: #453a14; --small-line: #e2c45f;
  --good: #82d3a3; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--page); color: var(--text); font: 1rem/1.55 system-ui, sans-serif;
  overflow-wrap: anywhere; }
main { max-width: 90rem; margin: 0 auto; padding: 2rem clamp(1rem, 4vw, 3rem) 5rem; }
h1, h2, h3, h4, h5 { line-height: 1.3; margin: 0; }
h1 { font-size: 1.75rem; }
h2 { font-size: 1.35rem; }
h3, header h2 { font-size: 1.05rem; margin: 2.25rem 0 .75rem; }
h4 { font-size: 1.1rem; max-width: 46rem; }
h5 { font-size: .9rem; margin: 0 0 .5rem; }
p, ul { max-width: 46rem; margin: .5rem 0; }
section, .rest, .unsteady { margin-top: 3.5rem; }
summary { cursor: pointer; }
summary h2 { display: inline; }
code { font: .95em ui-monospace, Consolas, monospace; }
.soft, .hint, .between, .label .id { color: var(--soft); }
.careful { border: 1px solid var(--line); background: var(--back); padding: .6rem .9rem; border-radius: 4px; }
.wide { overflow-x: auto; margin: 2rem 0 1rem; }
table { border-collapse: collapse; font-variant-numeric: tabular-nums; }
th, td { text-align: left; vertical-align: top; padding: .5rem 1.5rem .5rem 0; border-bottom: 1px solid var(--line);
  overflow-wrap: normal; }
thead th { white-space: nowrap; }
tbody th { font-weight: 600; min-width: 8.5rem; max-width: 17rem; }
td { min-width: 9rem; }
.hint { display: block; font-size: .8rem; font-weight: 400; line-height: 1.35; }
.between { margin-left: .5rem; font-size: .85rem; white-space: nowrap; }
.verdict { display: block; font-size: .875rem; }
.better { color: var(--good); }
.worse { color: var(--serious-line); }
a { color: inherit; text-underline-offset: .2em; }
article { border-top: 1px solid var(--line); padding: 1.25rem 0 1.5rem; }
.changes { list-style: none; padding: 0; display: flex; flex-wrap: wrap; gap: .25rem 1.25rem; font-size: .9rem; }
.changed { font-weight: 600; }
.sides { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 21rem), 1fr)); gap: 1.5rem 3rem;
  margin: 1rem 0; }
.side { min-width: 0; max-width: 46rem; }
.answer + .label { margin-top: .6rem; }
.label + .answer { margin-top: 1.5rem; }
.label { border-left: 3px solid var(--line); padding-left: .8rem; font-size: .9rem; }
.label p { margin: .15rem 0; }
.words { white-space: pre-wrap; }
.quote, .text { display: block; background: var(--back); padding: .6rem .8rem; margin: .5rem 0;
  border-radius: 4px; max-width: 46rem; }
.given { min-width: 0; font-size: .925rem; }
@media (max-width: 40rem) { th, td { padding-right: .75rem; } tbody th { min-width: 7rem; } td { min-width: 7.5rem; } }
mark { color: inherit; padding: .05em .1em; }
.serious { background: var(--serious); text-decoration: underline solid var(--serious-line) 2px; font-weight: 600;
  text-underline-offset: .2em; }
.small { background: var(--small); text-decoration: underline dotted var(--small-line) 2px;
  text-underline-offset: .2em; }
"""


class Html(str):
    """What is markup already. Any other text is escaped before it gets into the page."""


def _text(text: str) -> Html:
    if isinstance(text, Html):
        return text
    return Html(escape(FORBIDDEN.sub("\ufffd", re.sub("\r\n?", "\n", text)), quote=False))


def _tag(name: str, *inside: str, **attributes: str) -> Html:
    """An element. `class_` is `class`. No text of others may be an attribute."""
    said = "".join(f' {key.strip("_").replace("_", "-")}="{escape(value)}"' for key, value in attributes.items())
    return Html(f"<{name}{said}>{''.join(map(_text, inside))}</{name}>")


def _lines(*blocks: str) -> Html:
    return Html("\n".join(_text(one) for one in blocks if one))


def _quoted(words: Sequence[str]) -> list[str]:
    """Texts of others within a sentence, each unable to turn the direction of what stands beside it."""
    return [one for text in words for one in (", ", Html(f"\u201c{_tag('bdi', ' '.join(text.split()))}\u201d"))][1:]


def write_page(done: Comparison, run: Run, judging: Judging) -> Path:
    """Beside the run's other files, in place of an older one."""
    path = run.folder / "page.html"
    try:
        replace_file(path, page(done, run, judging).encode())
    except OSError as error:
        raise LyraError(f"the page can't be written: {error}") from error
    return path


def page(done: Comparison, run: Run, judging: Judging) -> str:
    """Of a run whose answers all have their labels."""
    texts = _Texts(run, judging)
    first, *others = done.rows
    variants = [texts.variant(first, row, place) for place, row in enumerate(others, 1)]
    name = f"The answers of {done.project}"
    policy = base64.b64encode(hashlib.sha256(STYLE.encode()).digest()).decode()
    decided = [entry for entry, _ in variants if entry]
    body = _lines(
        _tag(
            "header",
            _lines(
                *_top(done, name),
                _tag("nav", _lines(_tag("h2", "The answers that decided"), _tag("ul", _lines(*decided))))
                if decided
                else "",
            ),
        ),
        *(section for _, section in variants),
        _tag("section", _tag("p", "There is only one setting, so there is nothing that it could be judged against."))
        if not others
        else "",
        texts.made_up_too(done.rows),
        texts.unsteady(),
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{policy}'; base-uri 'none'; \
form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_text(name)}</title>
<style>{STYLE}</style>
</head>
<body>
{_tag("main", body)}
</body>
</html>
"""


# --- the top --------------------------------------------------------------------------------------------------


def _top(done: Comparison, name: str) -> list[Html]:
    before = f"before is the saved result {done.against}. " if done.against else ""
    return [
        _tag("h1", name),
        _tag(
            "p",
            f"Pipeline {done.pipeline}, asked on {done.at.astimezone():%Y-%m-%d at %H:%M}. {before}There are "
            f"{done.answerable} questions with an answer in the documents, and {done.unanswerable} without.",
        ),
        _tag(
            "p",
            "This page is on your computer only. It holds texts of the project\u2019s documents, so think of that "
            "before you send it to somebody.",
            class_="careful",
        ),
        _table(done),
        _listed("Errors", "errors", errors(done)),
        _listed("Notes", "notes", notes(done)),
        _tag("h2", "How to read the answers"),
        _tag(
            "p",
            _tag("mark", "Words like these", class_="serious"),
            " are made up, and could change what somebody does or believes. ",
            _tag("mark", "Words like these", class_="small"),
            " aren\u2019t in what the model was given either, but change nothing, so they don\u2019t count.",
        ),
        _tag(
            "p",
            "If a label is wrong, tell Claude the id under the answer and what is right, for instance \u201c",
            _tag("code", "k3f9ab"),
            " isn\u2019t made up\u201d. Your label counts more than the judge\u2019s.",
        ),
    ]


def _table(done: Comparison) -> Html:
    """A line for each number, a column for each row of the comparison."""
    lines = []
    for column in columns(done.rows, done.lower_is_better):
        cells = [_tag("th", _tag("span", column.name, class_="name"), _hint(column.name), scope="row")]
        for place, row in enumerate(done.rows):
            between = column.between[place] if column.between else ""
            inside = [column.cells[place], _tag("span", between, class_="between") if between else ""]
            if one := row.against.get(column.measured):
                said: str = (
                    one.verdict if one.verdict == "can't tell" else _tag("strong", one.verdict, class_=one.verdict)
                )
                why = ", ".join(filter(None, [counts(column.measured, one), p_value(one.p)]))
                inside.append(_tag("span", said, f": {why}", class_="verdict"))
            cells.append(_tag("td", _spaced(*inside)))
        lines.append(_tag("tr", *cells))
    head = _tag("tr", _tag("td"), *(_tag("th", row.name, scope="col") for row in done.rows))
    first = done.rows[0].name
    said = f" A verdict is against {first}, and p is corrected for the number of variants." if done.rows[1:] else ""
    return _lines(
        _tag(
            "div",
            _tag("table", _tag("thead", head), _tag("tbody", _lines(*lines))),
            class_="wide",
            tabindex="0",
            role="region",
            aria_label="The numbers",
        ),
        _tag("p", f"The percentages say where the true share lies, with 95% certainty.{said}", class_="soft"),
    )


def _hint(name: str) -> Html:
    return Html(f" {_tag('span', HINTS[name], class_='hint')}") if name in HINTS else Html("")


def _spaced(*inside: str) -> Html:
    return Html(" ".join(_text(one) for one in inside if one))


def _listed(heading: str, kind: str, items: Sequence[str]) -> Html:
    if not items:
        return Html("")
    entries = [_tag("li", _tag("bdi", one)) for one in items]
    return _lines(_tag("h2", heading), _tag("ul", _lines(*entries), class_=kind))


# --- the answers ----------------------------------------------------------------------------------------------


class _Texts:
    def __init__(self, run: Run, judging: Judging) -> None:
        self.run, self.judging = run, judging
        self._shown: set[tuple[str, str]] = set()  # row and question, of the answers that decided

    def variant(self, first: Row, row: Row, place: int) -> tuple[Html | None, Html]:
        """The questions of which `right` or `made up` isn't the same as in the first row, with an entry that leads
        there from the top."""
        groups: dict[str, list[Html]] = {kind: [] for kind in IDS}
        for question in self.run.questions:
            changes = self._changes(first, row, question)
            if not changes:
                continue
            ways = {won for won, _ in changes}
            kind = "Won and lost at once" if len(ways) == 2 else "Won" if True in ways else "Lost"
            groups[kind].append(self._pair(first, row, question, [text for _, text in changes]))
            self._shown |= {(first.name, question.key), (row.name, question.key)}
        heading, found = f"{row.name} against {first.name}", []
        links: list[str] = []
        for kind, cards in groups.items():
            if cards:
                said, id = f"{kind}: {len(cards)} question{'s' * (len(cards) != 1)}", f"{place}-{IDS[kind]}"
                found.append(_tag("div", _lines(_tag("h3", said), *cards), class_="group", id=id))
                links += [", " if links else f"{heading}: ", _tag("a", said, href=f"#{id}")]
        if not row.results:
            found = [_tag("p", "It failed at the first question: ", _tag("bdi", row.error or ""))]
        elif not found:
            text = "No question was won or lost: the same ones are right under both, and the same ones made up."
            found = [_tag("p", text)]
        section = _tag("section", _lines(_tag("h2", heading), *found), class_="variant")
        return _tag("li", *links) if links else None, section

    def _changes(self, first: Row, row: Row, question: Question) -> list[tuple[bool, str]]:
        """What is different, and whether that is better."""
        found = []
        for measured in (RIGHT, MADE_UP):
            before, now = (
                one.answers.values.get(measured, {}).get(question.key) if one.answers else None for one in (first, row)
            )
            if before is None or now is None or before == now:
                continue
            of, name = self.run.about.runs, title(measured, ())
            if of == 1:
                text = f"{name} under {row.name if now else first.name} only"
            else:
                shares = [
                    f"{round(share * of)} of {of} under {one.name}" for share, one in ((before, first), (now, row))
                ]
                text = f"{name}: {', '.join(shares)}"
            found.append(((now > before) == (measured == RIGHT), text))
        return found

    def _pair(self, first: Row, row: Row, question: Question, changes: list[str]) -> Html:
        sides = [(one.name, self._answers(one.name, question)) for one in (first, row)]
        return self._card(
            question,
            _tag("ul", *(_tag("li", one, class_="changed") for one in changes), class_="changes"),
            _tag(
                "div",
                *(
                    _tag("div", _lines(_tag("h5", name), *(self._answer(line) for line in lines)), class_="side")
                    for name, lines in sides
                ),
                class_="sides",
            ),
            self._behind(question, sides),
        )

    def _card(self, question: Question, *inside: Html) -> Html:
        none = _tag("p", "The documents don\u2019t answer this.", class_="soft") if not question.answerable else ""
        return _tag("article", _lines(_tag("h4", question.query, dir="auto"), none, *inside))

    def _answers(self, row: str, question: Question) -> list[Line]:
        return [line for line in self.run.answers(row, question.key) if line.answer is not None]

    def _answer(self, line: Line, label: Labelled | None = None) -> Html:
        """With its label, which is the one that counts unless another is given."""
        label = label or self.judging.label(line)
        answer = line.answer or ""
        if not answer.strip():
            return _tag("p", "The answer is empty, which counts as wrong.", class_="soft")
        shown = _tag("div", *_words(answer, label.label if label else None), class_="answer", dir="auto")
        if label is None:
            return shown
        who = "you" if label.by == "user" else "the judge"
        said = [*_said(label.label), _tag("p", _tag("code", label.id), f", by {who}", class_="id")]
        return _lines(shown, _tag("div", _lines(*said), class_="label"))

    def _behind(self, question: Question, sides: list[tuple[str, list[Line]]]) -> Html:
        """The quotes, and what each answer was given."""
        given = [(f" under {name}", self._given(lines)) for name, lines in sides]
        parts = []
        if question.answerable:
            many = "one of these is enough" if len(question.expect) > 1 else "in the documents\u2019 words"
            quotes = [_tag("span", *_words(quote), class_="quote", dir="auto") for quote in question.expect]
            parts.append(_tag("div", _tag("h5", f"What was expected, {many}"), *quotes, class_="expected"))
        if len(given) == 2 and given[0][1] == given[1][1]:
            given = [(", the same for both", given[0][1])]
        blocks = []
        for name, by_texts in given:
            inside = [_tag("h5", f"What the model was given{name}")]
            for texts, numbers in by_texts.items():
                if len(by_texts) > 1:
                    inside.append(_tag("p", f"For answer {', '.join(map(str, numbers))}:"))
                if not any(texts):
                    inside.append(_tag("p", "Nothing.", class_="soft"))
                inside += [_tag("span", *_words(text), class_="text", dir="auto") for text in texts if text]
            blocks.append(_tag("div", _lines(*inside), class_="given"))
        parts.append(_tag("div", *blocks, class_="sides"))
        what = "What was expected, and what the model was given" if question.answerable else "What the model was given"
        return _tag("details", _tag("summary", what), _lines(*parts))

    def _given(self, lines: list[Line]) -> dict[tuple[str, ...], list[int]]:
        """The texts, and the numbers of the answers that were given these."""
        found: dict[tuple[str, ...], list[int]] = {}
        for line in lines:
            found.setdefault(tuple(self.run.given(line) or ()), []).append(line.number)
        return found

    def made_up_too(self, rows: Sequence[Row]) -> Html:
        """The answers with a serious addition that didn't decide anything, by row."""
        found = []
        for row in rows:
            cards = []
            for question in self.run.questions:
                if (row.name, question.key) in self._shown or question.key not in row.results:
                    continue
                lines = [
                    line
                    for line in self._answers(row.name, question)
                    if line.given is not None and (label := self.judging.label(line)) and label.label.serious
                ]
                if lines:
                    side = _tag("div", _lines(*map(self._answer, lines)), class_="side")
                    cards.append(self._card(question, side, self._behind(question, [(row.name, lines)])))
            if cards:
                found += [_tag("h3", row.name), *cards]
        return _folded("rest", "Other answers with something made up", found)

    def unsteady(self) -> Html:
        """The answers of which the judge didn't say the same twice."""
        cards = []
        questions = {question.key: question for question in self.run.questions}
        for item, first, second in self.judging.disagreed:
            line, question = self.run.lines[item.row, item.question, item.number], questions[item.question]
            again = _tag("div", _lines(_tag("p", "The second time:"), *_said(second)), class_="label")
            side = _tag("div", _lines(self._answer(line, Labelled(item.id, "judge", first)), again), class_="side")
            cards.append(self._card(question, side, self._behind(question, [(item.row, [line])])))
        return _folded("unsteady", "Answers that the judge labelled in two ways", cards)


def _folded(kind: str, heading: str, inside: list[Html]) -> Html:
    if not inside:
        return Html("")
    return _tag("details", _tag("summary", _tag("h2", heading)), _lines(*inside), class_=kind)


def _said(label: Label) -> Iterator[Html]:
    """A label in words, with those that it names."""
    does = _tag("strong", "says that it isn\u2019t there" if label.does == "not_there" else label.does)
    yield _tag("p", does, *([": ", *_quoted([label.words])] if label.words else []))
    if serious := [one.words for one in label.additions if one.serious]:
        yield _tag("p", _tag("strong", "made up"), ": ", *_quoted(serious))
    if small := [one.words for one in label.additions if not one.serious]:
        yield _tag("p", "small additions: ", *_quoted(small))


def _words(text: str, label: Label | None = None) -> list[Html]:
    """A text with the additions marked, and most of a long one folded."""
    marks = bytearray(len(text))
    for one in sorted(label.additions if label else [], key=lambda one: one.serious):  # the serious over the small
        for start, end in find_words(text, one.words):
            marks[start:end] = bytes([SERIOUS if one.serious else SMALL]) * (end - start)

    def piece(start: int, end: int) -> Html:
        parts: list[str] = []
        for kind, places in groupby(range(start, end), marks.__getitem__):
            of = list(places)
            words = text[of[0] : of[-1] + 1]
            parts.append(_tag("mark", words, class_="serious" if kind == SERIOUS else "small") if kind else words)
        return _tag("span", *parts, class_="words")

    if len(text) <= FOLDED_FROM:
        return [piece(0, len(text))]
    cut = text.rfind(" ", BEFORE_FOLD - 200, BEFORE_FOLD) + 1 or BEFORE_FOLD
    more = ", some of them marked" if any(marks[cut:]) else ""
    rest = _tag("details", _tag("summary", f"The other {len(text) - cut:,} characters{more}"), piece(cut, len(text)))
    return [piece(0, cut), rest]
