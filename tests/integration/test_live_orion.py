"""Lyra against the real Orion, with the manifest in the user's own Lyra home. `uv run pytest -m live` on that machine."""

from __future__ import annotations

import json
import re
import subprocess
import unicodedata
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from lyra.engine import Engine
from lyra.errors import StageFailed
from lyra.manifest import Manifest
from lyra.questions import Question, questions_path, read_questions
from tests.unit.test_cli import LYRA

pytestmark = [pytest.mark.live, pytest.mark.timeout(1200)]
REPO = Path(__file__).resolve().parents[2]
ORACLE = REPO / "scripts" / "oracle.py"
NO_SUCH_MODEL = {"model": "no-such-model:latest"}


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    engine = Engine()
    yield engine
    engine.close()


def usable(engine: Engine, project: str) -> Manifest:
    known = {status.name: status.manifest for status in engine.projects()}
    manifest = known.get(project)
    if manifest is None or manifest.root is None:
        pytest.skip(f"there is no usable manifest {project!r} here")
    return manifest


def through_lyra(engine: Engine, project: str) -> dict[str, Any]:
    """What the `query` pipeline returned, as the oracle reads it."""
    query = usable(engine, project).check.query
    assert query
    run = engine.run_pipeline(project, "query", {"query": query})
    assert run.status == "ok", run.error
    engine.stop(project)  # its models would take the memory that the direct call needs
    seen: dict[str, Any] = {"query": query}
    for step in run.steps:
        documents = [document.model_dump() for document in step.output.documents or []]
        seen[step.stage] = {"args": step.args, "documents": documents}
    return seen


def compared_with_the_target(manifest: Manifest, seen: dict[str, Any], folder: Path, **changed: Any) -> tuple[int, str]:
    """Call the same functions without Lyra. `changed` alters the direct call's arguments for `retrieve`."""
    retrieve = seen["retrieve"] | {"args": seen["retrieve"]["args"] | changed}
    file = folder / "lyra.json"
    file.write_text(json.dumps(seen | {"retrieve": retrieve}), encoding="utf-8")
    return oracle(manifest, file)


def oracle(manifest: Manifest, *args: Path | str) -> tuple[int, str]:
    direct = subprocess.run(
        [str(manifest.python), str(ORACLE), *map(str, args)],
        cwd=manifest.root,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=900,
    )
    print(direct.stdout)
    return direct.returncode, direct.stdout + direct.stderr[-2000:]


@pytest.fixture(scope="module")
def seen(engine: Engine) -> dict[str, Any]:
    return through_lyra(engine, "orion")


def test_the_results_are_the_targets_own(engine: Engine, seen: dict[str, Any], tmp_path: Path) -> None:
    code, told = compared_with_the_target(usable(engine, "orion"), seen, tmp_path)
    assert code == 0, told


def test_the_comparison_notices_another_k(engine: Engine, seen: dict[str, Any], tmp_path: Path) -> None:
    code, told = compared_with_the_target(usable(engine, "orion"), seen, tmp_path, k=2)
    assert code == 1 and "retrieve: Lyra has" in told


def test_a_model_that_is_not_installed(engine: Engine) -> None:
    """Orion itself answers with an apology."""
    usable(engine, "orion")
    with pytest.raises(StageFailed, match="no-such-model"):
        engine.run_stage("orion", "generate", {"query": "What is Drylab?"}, NO_SUCH_MODEL)


@pytest.fixture(scope="module")
def questions(engine: Engine) -> list[Question]:
    usable(engine, "orion")
    found = read_questions(questions_path(engine.home, "orion"))
    if not found:
        pytest.skip("Orion has no questions here")
    return found


@pytest.fixture(scope="module")
def comparison(engine: Engine, questions: list[Question], tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The file that `lyra compare --json` prints."""
    engine.stop("orion")  # the command starts a process of its own
    command = [LYRA, "compare", "orion", "query", "--with", "wider", "--json"]
    done = subprocess.run(command, capture_output=True, timeout=900, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    file = tmp_path_factory.mktemp("comparison") / "comparison.json"
    file.write_bytes(done.stdout)
    return file


def test_a_comparison_has_the_numbers_of_the_target(engine: Engine, comparison: Path) -> None:
    code, told = oracle(usable(engine, "orion"), comparison, questions_path(engine.home, "orion"))
    assert code == 0, told
    assert re.findall(r"^(\w+): \d+ of \d+ found, \d+ of \d+ silent", told, re.M) == ["baseline", "wider"]


def test_another_k_shows_in_the_comparison(engine: Engine, comparison: Path) -> None:
    code, told = oracle(usable(engine, "orion"), comparison, questions_path(engine.home, "orion"), "--k", "2")
    assert code == 1 and "baseline: question " in told


def essence(text: str) -> str:
    return re.sub(r"[\W_]", "", unicodedata.normalize("NFKC", text).casefold())


def test_nothing_of_the_questions_is_in_this_public_repo(questions: list[Question]) -> None:
    def leaked(text: str) -> list[str]:
        held = essence(text)
        return [secret for secret in secrets if essence(secret) in held]

    secrets = [text for one in questions for text in (one.query, *one.expect)]
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, check=True, encoding="utf-8")
    texts = {name: (REPO / name).read_text("utf-8", "replace") for name in listed.stdout.split("\0") if name}
    evidence = texts["specs/v3/evidence/real-run.md"]
    for secret in secrets:  # put in on purpose, each is found
        assert secret in leaked(f"{evidence}\n- {secret}\n")
    assert {name: found for name, text in texts.items() if (found := leaked(text))} == {}
