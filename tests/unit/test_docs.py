"""What the docs say about Lyra: its names held against the source, and the output of its commands against a run."""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

import pytest

from lyra import manifest
from lyra.models import Mapping
from tests.toy import TOY_ROOT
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
        r"^```\n(lyra (?:init|check|compare) [^\n]+)\n```\n(?:\n```\n(.*?)^```$)?", text, re.MULTILINE | re.DOTALL
    )


def steady(output: str) -> str:
    """Without the times, and without the width that they give their column."""
    output = re.sub(r"^  ok in [\d.]+ s$", "  ok", output, flags=re.MULTILINE)
    output = re.sub(r" +seconds$", " seconds", output, flags=re.MULTILINE)
    return re.sub(r"^((?:baseline|strict|before|now) .*\S) +[\d.e-]+$", r"\1", output, flags=re.MULTILINE)


@pytest.mark.timeout(240)  # it runs the command six times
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
        "lyra compare toy",
        "lyra compare toy --save main",
        "lyra compare toy --against main",
    ]
    for command, output in shown:
        if "--with" in command:
            (home / "questions").mkdir()
            shutil.copy(REPO / "docs" / "toy-questions.toml", home / "questions" / "toy.toml")
        if "--against" in command:
            whole = "Dogs bark at strangers. A dog learns its name within days."
            edit(rag / "toy" / "search.py", (whole, whole.replace("its name", 'its", "dog-2": "name')))
        done = lyra(home, *command.split()[1:])
        assert done.returncode == ("--against" in command), done
        assert not output or steady(done.stdout) == steady(output)


def test_the_example_questions_are_those_of_the_file() -> None:
    questions = (REPO / "docs" / "toy-questions.toml").read_text(encoding="utf-8")
    shown = re.findall(r"^\[\[questions\]\]\n(?:\w.*\n)+", README + MEASURING, re.MULTILINE)
    assert len(shown) == 3 and all(question in questions for question in shown)


def test_the_table_of_how_many_questions_is_the_measured_one() -> None:
    measured = (REPO / "specs" / "v3" / "evidence" / "power.md").read_text(encoding="utf-8")
    lines = re.findall(r"^\| \d+ \| \d+% \| \d+% \|$", MEASURING, re.MULTILINE)
    assert len(lines) == 4 and all(line in measured for line in lines)
