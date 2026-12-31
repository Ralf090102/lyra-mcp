"""A comparison in cells and lines, for the terminal and for the page of a run: the same numbers in the same words."""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field

from lyra.measure import LOWER, MADE_UP, RIGHT, SCORES, Comparison, Difference, Mean, Row, Share
from lyra.stats import SIGNIFICANT


@dataclass(frozen=True)
class Column:
    """One number of each row."""

    name: str
    cells: list[str]
    between: list[str] = field(default_factory=list)  # for a share, where the true one lies, or nothing
    measured: str = ""  # as in `Row.against`, if rows are judged by it


def columns(rows: Sequence[Row], lower_is_better: Collection[str]) -> list[Column]:
    """Those that a row has a number for."""
    found: list[Column] = []

    def add(name: str, of: Callable[[Row], Share | Mean | None], between: bool = False, measured: str = "") -> None:
        shares = [of(row) for row in rows]
        if any(shares):
            spans = [_between(one) for one in shares] if between else []
            found.append(Column(name, [_share(one) for one in shares], spans, measured))

    def count(name: str, of: Callable[[Row], float | None], text: Callable[[float], str], measured: str = "") -> None:
        values = [of(row) for row in rows]
        if any(value is not None for value in values):
            found.append(Column(name, ["-" if one is None else text(one) for one in values], measured=measured))

    add("found", lambda row: row.found, True, "found")
    # After the last step it is `found`.
    for step in dict.fromkeys(step for row in rows for step in list(row.found_after)[:-1]):
        found.append(Column(f"after {step}", [str(row.found_after.get(step, "-")) for row in rows]))
    add("silent", lambda row: row.silent, measured="silent")
    count("rank", lambda row: row.rank, "{:.2f}".format, "rank")
    count("characters", lambda row: row.characters, "{:.0f}".format)
    add("facts", lambda row: row.answers.facts if row.answers else None)
    add("right", lambda row: row.answers.right if row.answers else None, True, RIGHT)
    add("made up", lambda row: row.answers.made_up if row.answers else None, True, MADE_UP)
    count("small", lambda row: row.answers.small if row.answers else None, str)
    add("not there", lambda row: row.answers.not_there if row.answers else None)
    for name in dict.fromkeys(name for row in rows for name in row.scores):
        cells = []
        for row in rows:
            mean = row.scores.get(name)
            some = f" of {mean.of}" if mean and mean.of != len(row.results) else ""
            cells.append(number(mean.value if mean else None, 3) + some)
        found.append(Column(title(SCORES + name, lower_is_better), cells, measured=SCORES + name))
    found.append(Column("seconds", [number(row.seconds, 2) for row in rows]))
    if any(row.failed for row in rows):
        found.append(Column("failed", [str(row.failed) for row in rows]))
    return found


def _share(one: Share | Mean | None) -> str:
    if one is None:
        return "-"
    return f"{one.count} of {one.of}" if isinstance(one, Share) else f"{one.value * 100:.0f}% of {one.of}"


def _between(one: Share | Mean | None) -> str:
    return f"{one.low * 100:.0f}-{one.high * 100:.0f}%" if isinstance(one, Share) else ""


def title(measured: str, lower_is_better: Collection[str]) -> str:
    """What a measure of `Row.against` is called."""
    name = measured.removeprefix(SCORES)
    if name == measured:
        return "made up" if measured == MADE_UP else measured
    return name + LOWER * (name in lower_is_better)


def counts(measured: str, one: Difference) -> str:
    """How many questions were won and lost, where a question can be."""
    return f"{one.won} won, {one.lost} lost" if measured in ("found", "silent", RIGHT, MADE_UP) else ""


def number(value: float | None, digits: int) -> str:
    if value is None:
        return "-"
    text = f"{value:.{digits}g}"
    return f"{value:.0f}" if "e+" in text else text


def p_value(p: float) -> str:
    """With as many digits as it takes to see on which side of the limit it is."""
    if p < 0.001:
        return "p < 0.001"
    texts = (f"{p:.{digits}f}".rstrip("0").rstrip(".") for digits in range(3, 9))
    return "p = " + next((text for text in texts if (float(text) <= SIGNIFICANT) == (p <= SIGNIFICANT)), str(p))


def errors(done: Comparison) -> list[str]:
    """For each row in which a question failed, how many did, and the first error."""
    return [
        f"{row.name}: {row.failed} question{'s' * (row.failed != 1)} failed{', the first' * (row.failed > 1)}: {row.error}"
        for row in done.rows
        if row.failed
    ]


def notes(done: Comparison) -> list[str]:
    """Those of the variants, by name if there are several, and those of the whole."""
    others = done.rows[1:]
    return [f"{row.name}: {note}" if len(others) > 1 else note for row in others for note in row.notes] + done.notes
