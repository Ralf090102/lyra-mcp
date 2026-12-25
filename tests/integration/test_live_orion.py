"""Lyra against the real Orion, with the manifest in the user's own Lyra home. `uv run pytest -m live` on that machine."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from lyra.engine import Engine
from lyra.errors import StageFailed

pytestmark = [pytest.mark.live, pytest.mark.timeout(1200)]
ORACLE = Path(__file__).resolve().parents[2] / "scripts" / "oracle.py"
NO_SUCH_MODEL = {"model": "no-such-model:latest"}


@pytest.fixture
def engine() -> Iterator[Engine]:
    engine = Engine()
    yield engine
    engine.close()


def compared_with_the_target(engine: Engine, project: str, folder: Path, **changed: Any) -> tuple[int, str]:
    """Run the `query` pipeline, then the same functions without Lyra. `changed` alters the direct call's arguments."""
    known = {status.name: status.manifest for status in engine.projects()}
    manifest = known.get(project)
    if manifest is None or manifest.root is None:
        pytest.skip(f"there is no usable manifest {project!r} here")
    query = manifest.check.query
    assert query
    run = engine.run_pipeline(project, "query", {"query": query})
    assert run.status == "ok", run.error
    engine.stop(project)  # its models would take the memory that the direct call needs
    seen: dict[str, Any] = {"query": query}
    for step in run.steps:
        documents = [document.model_dump() for document in step.output.documents or []]
        seen[step.stage] = {"args": step.args, "documents": documents}
    seen["retrieve"]["args"] |= changed
    file = folder / "lyra.json"
    file.write_text(json.dumps(seen), encoding="utf-8")
    direct = subprocess.run(
        [str(manifest.python), str(ORACLE), str(file)],
        cwd=manifest.root,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=900,
    )
    print(direct.stdout)
    return direct.returncode, direct.stdout + direct.stderr[-2000:]


def test_the_results_are_the_targets_own(engine: Engine, tmp_path: Path) -> None:
    code, told = compared_with_the_target(engine, "orion", tmp_path)
    assert code == 0, told


def test_the_comparison_notices_another_k(engine: Engine, tmp_path: Path) -> None:
    code, told = compared_with_the_target(engine, "orion", tmp_path, k=2)
    assert code == 1 and "retrieve: Lyra has" in told


def test_a_model_that_is_not_installed(engine: Engine) -> None:
    """Orion itself answers with an apology."""
    with pytest.raises(StageFailed, match="no-such-model"):
        engine.run_stage("orion", "generate", {"query": "What is Drylab?"}, NO_SUCH_MODEL)
