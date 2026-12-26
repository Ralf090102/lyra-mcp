"""Lyra against the real WiQAS, as in `test_live_orion.py`. It wants at least 8 GB of free memory."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from lyra.engine import Engine
from lyra.errors import StageFailed
from tests.integration.test_live_orion import NO_SUCH_MODEL, compared_with_the_target, engine, through_lyra, usable

__all__ = ["engine"]
pytestmark = [pytest.mark.live, pytest.mark.timeout(1200)]


@pytest.fixture(scope="module")
def seen(engine: Engine) -> dict[str, Any]:
    return through_lyra(engine, "wiqas")


def test_the_results_are_the_targets_own(engine: Engine, seen: dict[str, Any], tmp_path: Path) -> None:
    code, told = compared_with_the_target(usable(engine, "wiqas"), seen, tmp_path)
    assert code == 0, told


def test_the_comparison_notices_another_k(engine: Engine, seen: dict[str, Any], tmp_path: Path) -> None:
    code, told = compared_with_the_target(usable(engine, "wiqas"), seen, tmp_path, k=2)
    assert code == 1 and "retrieve: Lyra has" in told


def test_an_answer_and_its_score(engine: Engine) -> None:
    usable(engine, "wiqas")
    given = {"query": "ano ang bayanihan?", "reference": "Ang bayanihan ay pagtutulungan ng mga tao sa komunidad."}
    run = engine.run_pipeline("wiqas", "answer_and_score", given)
    assert run.status == "ok", run.error
    answer, score = run.steps
    assert answer.output.answer and score.output.scores
    assert 0 <= (score.output.scores["answer_similarity"] or -1) <= 1


def test_a_model_that_is_not_installed(engine: Engine) -> None:
    """WiQAS itself returns the error as the answer."""
    usable(engine, "wiqas")
    with pytest.raises(StageFailed, match="no-such-model"):
        engine.run_stage("wiqas", "generate", {"query": "ano ang bayanihan?"}, NO_SUCH_MODEL)
