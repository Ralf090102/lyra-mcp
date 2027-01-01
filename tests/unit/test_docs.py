"""What the docs say about Lyra: its names held against the source, and the output of its commands against a run.

The answers are judged by a rule here, which stands in for Claude. So these tests say nothing about how good a judge is.
"""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

import pytest

from lyra import manifest
from lyra.answers import newest_complete
from lyra.judging import Label, open_judging
from lyra.models import Mapping
from tests.toy import TOY_ROOT, label, with_answers
from tests.unit.test_cli import edit, lyra

REPO = Path(__file__).resolve().parents[2]
README = (REPO / "README.md").read_text(encoding="utf-8")
MEASURING = (REPO / "docs" / "measuring.md").read_text(encoding="utf-8")


def rows(heading: str) -> list[str]:
    """The first column of the table under a heading."""
    section = re.split(r"^#+ ", README.partition(f"\n{heading}\n")[2], maxsplit=1, flags=re.MULTILINE)[0]
    return re.findall(r"^\| `(.+?)` \|", section, re.MULTILINE)


@pytest.mark.parametrize(
    ("heading", "keys"),
    [
        ("### Top level", [field.alias or name for name, field in manifest._File.model_fields.items()]),
        ("### `[stages.<name>]`", [name for name in manifest.Stage.model_fields if name != "name"]),
        ("### `[stages.<name>.output]`", list(Mapping.model_fields)),
        ("### `[pipelines.<name>]`", list(manifest.Pipeline.model_fields)),
        ("### `[variants.<name>]`", list(manifest.Variant.model_fields)),
        ("### `[check]`", list(manifest.Check.model_fields)),
        ("### `[answers]`", list(manifest.Answers.model_fields)),
    ],
)
def test_the_manifest_reference_has_every_key_and_no_other(heading: str, keys: list[str]) -> None:
    documented = [key for key in rows(heading) if key not in ("retrieve", "rerank", "generate", "evaluate")]
    assert sorted(documented) == sorted(keys)


def test_every_quoted_message_is_in_the_source() -> None:
    source = "".join(path.read_text(encoding="utf-8") for path in (REPO / "src" / "lyra").rglob("*.py"))
    messages = rows("## Troubleshooting")
    assert len(messages) > 10
    for message in messages:
        parts = re.sub(r"during \w+:", "during {phase}:", message).split("…")
        assert all(part.strip() in source for part in parts), message


def examples(text: str) -> list[tuple[str, str]]:
    """Each command in a block of its own, with the output in the next block, or nothing if text comes first."""
    return re.findall(
        r"^```\n(lyra (?:init|check|compare|answers) [^\n]+)\n```\n(?:\n```\n(.*?)^```$)?",
        text,
        re.MULTILINE | re.DOTALL,
    )


def steady(output: str) -> str:
    """Without the times, and without the width that they give their column."""
    lines, timed = [], False
    for line in re.sub(r"^  ok in [\d.]+ s$", "  ok", output, flags=re.MULTILINE).splitlines():
        timed = line.endswith(" seconds") or timed and bool(line)
        lines.append(re.sub(r" +\S+$", "", line) if timed else line)
    return "\n".join(lines)


def judge(home: Path) -> None:
    run, _ = newest_complete(home, "toy")
    assert run
    judging = open_judging(run)
    number = 0
    while not judging.all_judged:
        number += 1
        items = [(item.question, answer) for item in judging.show(number) for answer in item.answers]
        labels = [Label.model_validate(label(question, one.answer) | {"id": one.id}) for question, one in items]
        judging, refused = judging.add(labels)
        assert not refused


@pytest.mark.timeout(240)  # it runs the command ten times
def test_the_outputs_are_what_a_reader_gets(tmp_path: Path) -> None:
    """In the docs' order, on the project that the README wraps, with the change that docs/measuring.md describes."""
    home, rag = tmp_path / "home", tmp_path / "toy_rag"
    shutil.copytree(TOY_ROOT, rag, ignore=shutil.ignore_patterns("__pycache__"))
    check, variant = (
        re.search(rf"```toml\n(\[{name}\].*?)```", README, re.DOTALL) for name in ("check", r"variants\.strict")
    )
    assert check and variant
    (command, drafted), *shown = examples(README) + examples(MEASURING)
    assert command.startswith("lyra init tests/fixtures/toy_rag --name toy --python")
    done = lyra(home, "init", rag, "--name", "toy", "--python", sys.executable)
    file = home / "projects" / "toy.toml"
    assert done.stdout.replace(str(file), "/home/you/.lyra/projects/toy.toml") == drafted
    draft = file.read_text(encoding="utf-8")
    file.write_text(draft[: draft.index("[check]")] + check[1] + variant[1], encoding="utf-8")

    assert [command for command, _ in shown] == [
        "lyra check toy",
        "lyra compare toy --with strict",
        "lyra compare toy answer --with chatty",
        "lyra answers toy",
        "lyra compare toy query",
        "lyra compare toy query --save main",
        "lyra compare toy query --against main",
    ]
    for command, output in shown:
        if command.endswith("--with chatty"):
            with_answers(README, file)
            assert lyra(home, "check", "toy").stdout.endswith("\n4 ok\n")  # as the part on hooks says
        if command == "lyra answers toy":
            judge(home)
        if command.endswith("--with strict"):
            (home / "questions").mkdir()
            shutil.copy(REPO / "docs" / "toy-questions.toml", home / "questions" / "toy.toml")
        if "--against" in command:
            whole = "Dogs bark at strangers. A dog learns its name within days."
            edit(rag / "toy" / "search.py", (whole, whole.replace("its name", 'its", "dog-2": "name')))
        done = lyra(home, *command.split()[1:])
        assert done.returncode == ("--against" in command), done
        printed = done.stdout
        if page := re.search(r"side by side: (.+)$", printed):
            assert Path(page[1]).is_relative_to(home / "answers" / "toy") and Path(page[1]).is_file()
            printed = printed.replace(page[1], "/home/you/.lyra/answers/toy/…/page.html")
        assert not output or steady(printed) == steady(output)


def test_the_example_questions_are_those_of_the_file() -> None:
    questions = (REPO / "docs" / "toy-questions.toml").read_text(encoding="utf-8")
    shown = re.findall(r"^\[\[questions\]\]\n(?:\w.*\n)+", README + MEASURING, re.MULTILINE)
    assert len(shown) == 4 and all(question in questions for question in shown)


def test_the_table_of_how_many_questions_is_the_measured_one() -> None:
    measured = (REPO / "specs" / "v3" / "evidence" / "power.md").read_text(encoding="utf-8")
    lines = re.findall(r"^\| \d+ \| \d+% \| \d+% \|$", MEASURING, re.MULTILINE)
    assert len(lines) == 4 and all(line in measured for line in lines)
