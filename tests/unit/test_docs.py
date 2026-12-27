"""What the README says about Lyra's own names, held against the source."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from lyra import manifest
from lyra.models import Mapping

REPO = Path(__file__).resolve().parents[2]
README = (REPO / "README.md").read_text(encoding="utf-8")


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
